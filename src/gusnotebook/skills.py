"""Skills — reusable instructions and snippets for agents and the notebook.

A skill is one directory holding a `SKILL.md`: YAML front matter (`name`,
`description`, optional `scope`) and a Markdown body. The same file serves three purposes:

  * **Claude, Codex and Pi** — `prompt_context()` reads the skills checked in
    this workspace each time the user submits a prompt. Skills can also be
    limited to linked projects or shared with inline AI cell generation.
  * **Claude commands** — `plugin_args()` provides the native slash commands.
  * **The notebook** — `code_of()` pulls the first Python block out of the body
    for the Skills picker, which inserts it as a cell. No model call: the point
    of a snippet is that you already know what you want.

Bundled skills are copied into the editable library once. Each copy includes
its own assets so changes are independent from project scaffolding.
"""

import hashlib
import json
import logging
import pathlib
import re
import shutil
import tempfile
import threading

from werkzeug.local import LocalProxy

from . import paths
from .persistence import atomic_write

BUNDLED_DIR = pathlib.Path(__file__).parent / "bundled_skills"
AGENT_SCOPES = ("agents", "agents-inline")
SCOPES = (*AGENT_SCOPES, "project")

# Laid out as a Claude Code plugin, because that's what makes `--plugin-dir`
# work: a manifest beside a `skills/` directory of SKILL.md files.
#
# In the state directory, not the package: skills are the user's own writing,
# created and edited through the app, and an upgrade that replaced site-packages
# would delete every one of them.
PLUGIN_DIR = LocalProxy(lambda: paths.state("skills"))
SKILLS_DIR = LocalProxy(lambda: PLUGIN_DIR / "skills")
MANIFEST = LocalProxy(lambda: PLUGIN_DIR / ".claude-plugin" / "plugin.json")

PLUGIN_NAME = "notebook-skills"

# Keep reusable code libraries outside of the instructions.
MAX_BYTES = 64 * 1024

# Allow a full-sized skill and its heading without letting a large library
# crowd out the project and focused document in the prompt hook.
MAX_CONTEXT_CHARS = MAX_BYTES + 4096

FRONT = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.S)
# ```python / ```py, or a bare fence: a snippet is Python here either way.
BLOCK = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S)

_lock = threading.RLock()
_command_plugins = {}


def _slug(name):
    """A directory name from a skill name: also the `/name` Claude answers to."""
    keep = [c.lower() if c.isalnum() else "-" for c in (name or "").strip()]
    out = "".join(keep).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out or "skill"


def ensure_plugin():
    """Create the plugin skeleton if it isn't there.

    Idempotent, and called before anything reads or writes: the directory is
    gitignored per-machine, so a fresh clone has no `skills/` at all and every
    entry point has to cope with that rather than assume a previous run made it.
    """
    with _lock:
        SKILLS_DIR.mkdir(parents=True, exist_ok=True)
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        if not MANIFEST.exists():
            MANIFEST.write_text(
                '{\n'
                f'  "name": "{PLUGIN_NAME}",\n'
                '  "description": "Scripting snippets and practices from the '
                'notebook app.",\n'
                '  "version": "0.1.0"\n'
                '}\n', encoding="utf-8")
    return PLUGIN_DIR


def plugin_args():
    """Expose manual slash commands without a second automatic skill source.

    Passing the library directly lets Claude discover and invoke unchecked
    skills. Give this terminal a manual-only plugin, leaving user files intact.
    Keep ownership of the temporary directory so cleanup never removes a path
    supplied by a caller.
    """
    with _lock:
        entries = all_skills()
        if not entries:
            return []
        plugin = tempfile.TemporaryDirectory(prefix="nb-claude-skills-")
        root = pathlib.Path(plugin.name)
        try:
            (root / ".claude-plugin").mkdir()
            shutil.copyfile(str(MANIFEST), root / ".claude-plugin" / "plugin.json")
            for skill in entries:
                directory = root / "skills" / skill["id"]
                directory.mkdir(parents=True)
                # Quote descriptions containing YAML punctuation, e.g. "Use: ...".
                description = json.dumps(skill["description"], ensure_ascii=False)
                (directory / "SKILL.md").write_text(
                    f"---\ndisable-model-invocation: true\ndescription: {description}\n---\n\n"
                    f"{_agent_body(skill)}\n", encoding="utf-8")
        except OSError:
            plugin.cleanup()
            raise
        # A running Claude keeps its launch-time copy even if the library
        # changes. Keep the matching menu labels for reattached browsers.
        commands = {f"{PLUGIN_NAME}:{s['id']}": s["description"][:120] or "Notebook skill"
                    for s in entries}
        _command_plugins[plugin.name] = (plugin, commands)
        return ["--plugin-dir", plugin.name]


def plugin_commands(command):
    with _lock:
        for flag, path in zip(command, command[1:]):
            if flag == "--plugin-dir" and path in _command_plugins:
                return _command_plugins[path][1]
    return {}


def release_plugin(path):
    with _lock:
        entry = _command_plugins.pop(path, None)
    if entry:
        entry[0].cleanup()


def _dirs():
    if not SKILLS_DIR.is_dir():
        return []
    return sorted((d for d in SKILLS_DIR.iterdir()
                   if d.is_dir() and (d / "SKILL.md").is_file()),
                  key=lambda d: d.name)


# --- parsing ---

def parse(text):
    """Split a SKILL.md into front matter and body.

    Legacy descriptions may contain unquoted YAML punctuation. Keep reading
    these as one-line strings alongside the editor's quoted strings.
    """
    m = FRONT.match(text or "")
    if not m:
        return {}, (text or "").strip()
    meta = {}
    for line in m.group(1).split("\n"):
        if ":" not in line or line.startswith((" ", "\t", "#")):
            continue
        k, _, v = line.partition(":")
        value = v.strip()
        if value.startswith('"'):
            try:
                meta[k.strip()] = json.loads(value)
                continue
            except ValueError:
                pass
        meta[k.strip()] = value.strip('"').strip("'")
    return meta, m.group(2).strip()


def code_of(body):
    """The first fenced block in the body — what the picker puts in a cell.

    The first, not all of them: later blocks in a well-written skill are usually
    a counter-example or the wrong way to do it, and concatenating them would
    produce a cell that contradicts itself.
    """
    m = BLOCK.search(body or "")
    return m.group(1).rstrip("\n") if m else ""


def _read(d):
    text = (d / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    meta, body = parse(text)
    return {
        "id": d.name,
        "name": meta.get("name") or d.name,
        "scope": meta["scope"] if meta.get("scope") in SCOPES else "agents",
        "description": meta.get("description") or "",
        "body": body,
        "code": code_of(body),
        "path": str(d / "SKILL.md"),
    }


# --- CRUD ---

def skill_ids():
    """List available names without loading skill contents."""
    with _lock:
        return [d.name for d in _dirs()]


def all_skills():
    ensure_plugin()
    out = []
    for d in _dirs():
        try:
            out.append(_read(d))
        except OSError:
            continue          # unreadable file: skip it, don't fail the list
    return out


def _skill_dir(sid):
    """Look up the exact directory listed in the picker. Only new names get slugged."""
    if not isinstance(sid, str) or sid in ("", ".", "..") or pathlib.Path(sid).name != sid:
        raise ValueError("Invalid skill id")
    return SKILLS_DIR / sid


def get(sid):
    d = _skill_dir(sid)
    if not (d / "SKILL.md").is_file():
        raise ValueError(f"no such skill: {sid}")
    return _read(d)


def _agent_body(skill):
    """Inline Markdown has no base directory. Resolve local template links
    against the editable copy, including after a rename or a new install.
    """
    root = pathlib.Path(skill["path"]).parent
    return re.sub(r"\]\((assets/[^)\n]+)\)",
                  lambda m: f"](<{root / m[1]}>)", skill["body"])


def _selected(enabled, scopes):
    selected = []
    with _lock:
        for sid in enabled:
            try:
                skill = get(sid)
                if skill["scope"] in scopes:
                    selected.append(skill)
            except (ValueError, OSError):
                continue  # A file may have been removed outside the app.
    return selected


def inline_context(enabled):
    """Inline AI cannot open files. Only send explicitly shared text."""
    context = "\n\n".join(f"## {s['name']}\n{s['description']}\n{s['body']}"
                          for s in _selected(enabled, ("agents-inline",)))
    if len(context) > MAX_CONTEXT_CHARS:
        raise ValueError("Too much skill text for inline AI. Uncheck some skills and try again.")
    return context


def prompt_context(enabled, *, scopes=AGENT_SCOPES, compact=False):
    """Read only the selected skills, in selection order, for this turn."""
    selected = _selected(enabled, scopes)
    if not selected:
        return ""
    start = ("GusNotebook skills enabled for this prompt. Apply only the skills "
             "relevant to the user's request and respect the current project rules.\n")
    end = "\nEnd of selected GusNotebook skills.\n\n"
    # Reserve a reference for every file before filling in complete bodies.
    # A large early selection must not silently displace later skills.
    parts = [f"\nRead the selected skill {s['id']} from {s['path']}\n" for s in selected]
    if compact:
        # Give small models enough information to load longer workflows on
        # demand, leaving room for the user's notebook and tool responses.
        parts = [f"\n{s['name']}: {s['description'][:160]} Read {s['path']} when relevant.\n"
                 for s in selected]
    limit = 4096 if compact else MAX_CONTEXT_CHARS
    remaining = limit - len(start) - len(end) - sum(map(len, parts))
    for i, skill in enumerate(selected):
        block = f"\n## {skill['name']}\n"
        if skill["description"]:
            block += skill["description"] + "\n"
        block += _agent_body(skill) + "\n"
        extra = len(block) - len(parts[i])
        if extra <= remaining and (not compact or len(block) <= 800):
            parts[i] = block
            remaining -= extra
    return start + "".join(parts) + end


def _compose(name, description, body, scope="agents"):
    desc = json.dumps(" ".join((description or "").split()), ensure_ascii=False)
    target = "" if scope == "agents" else f"scope: {scope}\n"
    return (f"---\nname: {_slug(name)}\ndescription: {desc}\n{target}---\n\n"
            f"{(body or '').strip()}\n")


def save(name, description, body, sid=None, *, scope=None):
    """Create a skill, or update the one at `sid`.

    Renaming moves the directory, because the directory name *is* the `/command`
    Claude offers — leaving it behind would give a renamed skill its old name in
    Claude's menu and its new one in the picker.
    """
    ensure_plugin()
    name = (name or "").strip()
    if not name:
        raise ValueError("a skill needs a name")
    body = body or ""
    if len(body.encode()) > MAX_BYTES:
        raise ValueError(
            "too long for a skill — this format is for snippets and practices; "
            "something this size belongs in an importable module")

    slug = _slug(name)
    with _lock:
        d = SKILLS_DIR / slug
        old = _skill_dir(sid) if sid is not None else None
        if old and not (old / "SKILL.md").is_file():
            raise ValueError("This skill was renamed or deleted. Reopen the skill list.")
        if scope is None:
            scope = _read(old)["scope"] if old else "agents"
        if scope not in SCOPES:
            raise ValueError("Invalid skill scope")
        if old != d and d.exists():
            raise ValueError(f"a skill called {slug} already exists")
        if old and old != d:
            old.rename(d)
        try:
            atomic_write(d / "SKILL.md", _compose(name, description, body, scope))
        except OSError:
            if old and old != d:
                d.rename(old)
            raise
        return _read(d)


def delete(sid):
    d = _skill_dir(sid)
    with _lock:
        if not (d / "SKILL.md").is_file():
            return False
        shutil.rmtree(d)
    return True


# These snippets predate the installation record. A missing one in an existing
# library may have been intentionally deleted or renamed.
_ORIGINAL_STARTERS = {"work-on-this-cell", "csv-peek", "df-overview", "sql-to-df", "checkpoint"}
# Exact shipped SKILL.md contents for the matplotlib and D3 plot-defaults
# starters. A user-edited file, even one with the same title, stays untouched.
_PLOT_DEFAULTS = {
    "d521c8ed4a3086b61841144a58995b55bdbbce971b063ffe82bab202ab89fb06",
    "1be80b9a4f574c9eef8ff39a80f538e1dd39435b43a940db852207bb58bb7af7",
}


def install_starters(store=None):
    """Offer each bundled skill once, including new workflows on upgrades.

    Keep a record separate from the editable copies so that even deleting the
    last skill is durable. An existing name always belongs to the user.
    """
    with _lock:
        record = PLUGIN_DIR / ".installed-skills.json"
        existing = MANIFEST.is_file() or bool(_dirs())
        ensure_plugin()
        try:
            installed = set(json.loads(record.read_text(encoding="utf-8")))
        except FileNotFoundError:
            installed = _ORIGINAL_STARTERS.copy() if existing else set()
        except (ValueError, TypeError, OSError):
            # The library is still usable. Preserve both it and the unreadable
            # record instead of accidentally bringing back deleted skills.
            logging.getLogger(__name__).warning("Cannot read skill installation record %s", record)
            return []
        made = []
        for source in sorted(BUNDLED_DIR.glob("*/SKILL.md")):
            sid = source.parent.name
            if sid in installed:
                continue
            target = SKILLS_DIR / sid
            if not target.exists():
                old = SKILLS_DIR / "plot-defaults" / "SKILL.md"
                if (sid == "d3-visualization" and old.is_file() and
                        hashlib.sha256(old.read_bytes()).hexdigest() in _PLOT_DEFAULTS):
                    meta, body = parse(source.read_text(encoding="utf-8"))
                    made.append(save(sid, meta["description"], body, sid="plot-defaults",
                                     scope=meta["scope"]))
                    if store:
                        store.replace_skill("plot-defaults", sid)
                else:
                    # Copy assets along with the instructions. Editing or deleting
                    # this copy must never change the project scaffolding template.
                    with tempfile.TemporaryDirectory(dir=str(PLUGIN_DIR)) as tmp:
                        staged = pathlib.Path(tmp) / sid
                        shutil.copytree(source.parent, staged)
                        staged.rename(target)
                    made.append(_read(target))
            installed.add(sid)
            atomic_write(record, json.dumps(sorted(installed)) + "\n")
        return made
