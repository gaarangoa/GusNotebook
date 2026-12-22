"""Session output destinations, independent of Files navigation and input selection."""

import json
import os
from pathlib import Path
import stat
import unicodedata

from .data_catalog import CatalogError, _directory, _relative
from .project_files import parent_fd, read_file

FOLDERS = ("code", "data", "models", "results")
FIELDS = {"organization", "artifacts", "folders", "allow_dataset_writes"}
IGNORE = (".venv/", "venv/", ".env", ".env.*", "__pycache__/", "*.pyc", ".pytest_cache/",
          ".ipynb_checkpoints/", ".DS_Store", ".gusnotebook/")


def defaults():
    # Opening the app or upgrading an old session must never write to its folder.
    return dict(organization="free", artifacts="", folders=dict(zip(FOLDERS, FOLDERS)),
                allow_dataset_writes=False)


def folder_name(title):
    """Use the session title as a single safe path component."""
    title = unicodedata.normalize("NFC", title)
    safe = "".join(c if c.isprintable() and c not in "/\\:" else "-" for c in title)
    return safe.strip(" .-") or "Session"


def _text(value):
    if not isinstance(value, str) or any(ord(c) < 32 for c in value) or len(value) > 4096:
        raise CatalogError("Use a plain folder path.")
    return value.strip()


def directory(value):
    try:
        path = Path(_text(value)).expanduser()
    except RuntimeError as exc:
        raise CatalogError("Choose an existing folder.") from exc
    if not path.is_absolute() or not path.is_dir():
        raise CatalogError("Select an existing folder on the session computer.")
    return str(path.resolve())


def _local_sources(catalog, path):
    return [s for s in catalog.sources() if s.get("kind") != "s3" and path.is_relative_to(s["path"])]


def check_destination(catalog, path, allowed_base=None):
    sources = _local_sources(catalog, path)
    if any(allowed_base is None or not allowed_base.is_relative_to(s["path"]) for s in sources):
        raise CatalogError("Keep outputs outside shared datasets, or explicitly select a writable "
                           "artifacts directory and allow dataset writes for this session.")
    if any(not s["writable"] for s in sources):
        raise CatalogError("The selected catalog folder is read-only.")
    if any(s.get("mount") and not os.path.ismount(s["mount"]) for s in sources):
        raise CatalogError("The dataset mount is offline.")


def _artifact_folder(value, title):
    """Accept either a parent or the session folder itself. Never create a missing mount."""
    name = folder_name(title)
    selected = Path(value)
    if unicodedata.normalize("NFC", selected.name).lower() == name.lower():
        target = Path(directory(str(selected.parent))) / selected.name
    else:
        target = Path(directory(value)) / name
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        raise CatalogError(f"The artifacts folder is a link or a file. Choose another folder: {target}")
    return target


def configure(catalog, root, current, changes, *, session_name):
    layout = {**current, **{k: changes[k] for k in FIELDS if k in changes}}
    if layout["organization"] not in ("standard", "free", "custom"):
        raise CatalogError("Choose Standard, Free or Custom organization.")
    if not isinstance(layout["allow_dataset_writes"], bool):
        raise CatalogError("Specify whether dataset writes are allowed.")
    names = layout["folders"]
    if not isinstance(names, dict) or set(names) != set(FOLDERS):
        raise CatalogError("Choose folders for code, data, models and results.")
    names = {key: _text(names[key]) for key in FOLDERS}
    if any(not name or name.startswith(".") or "/" in name or len(name) > 100 for name in names.values()):
        raise CatalogError("Use visible folder names without slashes.")
    if len(set(name.casefold() for name in names.values())) != len(FOLDERS):
        raise CatalogError("Use a distinct folder name for each category.")
    layout["folders"] = names
    value = _text(layout["artifacts"])
    # Save the final path so a later rename or unrelated settings edit does
    # not redirect old sessions or append the session name a second time.
    if value and "artifacts" in changes:
        base = _artifact_folder(value, session_name)
    else:
        base = Path(directory(value) if value else root)
    layout["artifacts"] = str(base) if value else ""
    if value and not os.access(base if base.exists() else base.parent, os.W_OK | os.X_OK):
        raise CatalogError("Choose a writable artifacts folder.")
    allowed = base if layout["artifacts"] and layout["allow_dataset_writes"] else None
    if layout["artifacts"] or layout["organization"] != "free":
        check_destination(catalog, base, allowed)
    dirs = destinations(root, layout)
    if layout["organization"] != "free":
        check_destination(catalog, Path(root))
        if base.is_relative_to(dirs["code"]) or any(dirs["code"].is_relative_to(dirs[k]) for k in FOLDERS[1:]):
            raise CatalogError("Keep generated artifacts separate from the code folder.")
        for k in FOLDERS:
            check_destination(catalog, dirs[k], None if k == "code" else allowed)
            if dirs[k].is_symlink() or (dirs[k].exists() and not dirs[k].is_dir()):
                raise CatalogError(f"Choose another folder for {k}. The destination is a link or a file.")
    if value and "artifacts" in changes and not base.exists():
        # Only the last component can be new. Check dataset permissions and
        # all layout conflicts before creating anything in the chosen folder.
        with _directory({"path": str(base.parent)}, Path(base.name), create=True):
            pass
    return layout


def destinations(root, layout):
    root = Path(root)
    base = Path(layout["artifacts"] or root)
    names = layout["folders"] if layout["organization"] == "custom" else {k: k for k in FOLDERS}
    paths = {k: (root if k == "code" else base) / names[k] for k in FOLDERS}
    if layout["organization"] == "free":
        paths["code"] = root
    paths.update(raw=paths["data"] / "raw", processed=paths["data"] / "processed",
                 notebooks=root if layout["organization"] == "free" else paths["code"] / "notebooks",
                 scripts=root if layout["organization"] == "free" else paths["code"] / "src",
                 tests=paths["code"] / "tests")
    for name in ("reports", "presentations", "figures", "tables", "metrics"):
        paths[name] = paths["results"] / name
    return paths


def apply_ignore(root, layout):
    """Add only absent patterns. Never initialize Git, stage files or edit the index."""
    if layout["organization"] == "free":
        return
    root = Path(root)
    paths = destinations(root, layout)
    patterns = [f"/{name}/" for name in (*FOLDERS[1:], "artifacts") if root / name != paths["code"]]
    for key in FOLDERS[1:]:
        if paths[key].is_relative_to(root):
            relative = paths[key].relative_to(root).as_posix()
            escaped = "".join("\\" + c if c in "\\[]*?" else c for c in relative)
            patterns.append("/" + escaped + "/")
    patterns.extend(IGNORE)
    target = root / ".gitignore"
    try:
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise CatalogError("The session .gitignore must be a regular file.")
        previous = read_file(target)
    except FileNotFoundError:
        info = None
        previous = b""
    existing = set(previous.splitlines())
    additions = [p.encode() for p in dict.fromkeys(patterns) if p.encode() not in existing]
    if not additions:
        return
    newline = b"\r\n" if b"\r\n" in previous else b"\n"
    prefix = newline if previous and not previous.endswith(b"\n") else b""
    # Preserve existing contents, permissions and line endings, even on shared volumes.
    with parent_fd(target) as (parent, name):
        flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        if info is None:
            flags |= os.O_CREAT | os.O_EXCL
        with os.fdopen(os.open(name, flags, 0o644, dir_fd=parent), "ab") as stream:
            current = os.fstat(stream.fileno())
            if info and (not os.path.samestat(info, current) or current.st_size != len(previous)
                         or current.st_nlink > 1):
                raise CatalogError("The session .gitignore changed or is linked. Check the file and try again.")
            stream.write(prefix + newline.join([b"# GusNotebook session outputs", *additions, b""]))


def describe(session):
    paths = destinations(session.root, session.layout)
    return dict(root=session.root, **session.layout, paths={k: str(v) for k, v in paths.items()})


def hint(session):
    """Small live instruction, with all inventories and folder creation deferred."""
    layout = session.layout
    mode = layout["organization"]
    quote = lambda value: json.dumps(value, ensure_ascii=False)
    code, data, models, results = (layout["folders"][k] if mode == "custom" else k for k in FOLDERS)
    source = "Keep existing code layout." if mode == "free" else f"Code in {code}/ (notebooks/, src/, tests/)."
    writes = ("Only selected outputs or requested reusable copies (standardized --source INPUT) in writable datasets."
              if layout["allow_dataset_writes"] else "Shared datasets are read-only.")
    return (f"Session root {quote(session.root)}. {source} "
            f"Outputs under {quote(layout['artifacts']) if layout['artifacts'] else 'session root'}: "
            f"{data}/raw/ downloads, {data}/processed/ derived data, {models}/ models, "
            f"{results}/ for reports/ (HTML, PDF), presentations/, figures/, tables/, metrics/. "
            f"Create folders as needed. {writes} Never overwrite raw inputs. "
            "Use `gusnb data output KIND NAME [--source INPUT]` for new paths.\n")


def output(session, catalog, kind, filename, source=None):
    """Resolve a new file and prepare only its parents. A source never changes the base implicitly."""
    paths = destinations(session.root, session.layout)
    kind = _text(kind)
    relative = _relative(_text(filename))
    if not relative.parts:
        raise CatalogError("Give a relative filename.")
    allowed = None
    if kind == "standardized":
        if not source or not session.layout["allow_dataset_writes"]:
            raise CatalogError("Reusable copies require an explicit source and session dataset writes.")
        row, item = catalog.resolve("", source)
        if row.get("kind") == "s3":
            raise CatalogError("Use a mounted folder for reusable copies.")
        catalog.info("", source, session, schema=False)
        base = Path(row["path"])
        allowed = base
        folder = item.parent
        if "raw" in folder.parts:
            pos = folder.parts.index("raw") + 1
            raw, folder = Path(*folder.parts[:pos]), Path(*folder.parts[pos:])
        else:
            raw = Path() if base.name == "raw" else Path("raw")
        relative = raw / "standardized" / folder / relative
    elif kind in paths:
        code = kind in ("code", "notebooks", "scripts", "tests")
        base = Path(session.root if code else session.layout["artifacts"] or session.root)
        if not code and session.layout["artifacts"] and session.layout["allow_dataset_writes"]:
            allowed = base
        if source:
            row, item = catalog.resolve("", source)
            folder = item.parent
            if "raw" in folder.parts:
                folder = Path(*folder.parts[folder.parts.index("raw") + 1:])
            relative = _relative(row["name"]) / folder / relative
        relative = paths[kind].relative_to(base) / relative
    else:
        raise CatalogError("Unknown output category.")
    path = base / relative
    check_destination(catalog, path, allowed)
    with _directory({"path": str(base)}, relative.parent, create=True) as fd:
        try:
            os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return path
    raise CatalogError("This file already exists. Choose another filename.")
