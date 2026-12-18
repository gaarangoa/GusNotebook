"""Document-specific input choices shared by the agent hooks and managed data APIs."""

import hashlib
import json
from pathlib import Path
import re
from time import monotonic

from flask import current_app, request

from . import catalog_s3 as s3
from .data_catalog import CatalogError, DataCatalog, _relative
from .document_formats import notebook_format
from .terminals import AGENT_KINDS


class DataDenied(ValueError):
    pass


def document(session, path):
    if (not isinstance(path, str) or path not in session.tabs or
            not (notebook_format(path) or Path(path).suffix.lower() in (".html", ".htm"))):
        raise CatalogError("Open a notebook or HTML document in this session first.")
    return path


def validate(catalog, inputs, previous):
    if not isinstance(inputs, list) or len(inputs) > 500:
        raise CatalogError("Choose up to 500 files or folders.")
    rows = []
    sources = None
    for item in inputs:
        if not isinstance(item, dict) or type(item.get("folder")) is not bool:
            raise CatalogError("Choose a file or folder.")
        path, folder = item.get("path"), item["folder"]
        if not isinstance(path, str) or not path or "\0" in path or len(path) > 4096:
            raise CatalogError("Invalid data path.")
        if not isinstance(item.get("source", ""), str):
            raise CatalogError("Invalid data source.")
        if sources is None and item.get("source") and item not in previous:
            sources = {s["id"]: s for s in catalog.sources()}
        source = sources.get(item.get("source")) if sources else None
        if item in previous:
            # An unavailable mount must not prevent removing another choice.
            row = item
        elif path.startswith("s3://"):
            if not source or not s3.remote(source) or not (path + "/").startswith(source["path"] + "/"):
                raise CatalogError("Select the object in its registered S3 source.")
            rel = _relative(path[len(source["path"]) + 1:])
            path = source["path"] + ("/" + str(rel) if rel.parts else "")
            if folder:
                s3.check(dict(source, path=path))
            else:
                s3.info(source, rel, schema=False)
            row = dict(path=path, folder=folder, source=source["id"])
        else:
            location = Path(path)
            if not location.is_absolute() or ".." in location.parts:
                raise CatalogError("Choose an absolute local path.")
            if location.is_symlink():
                raise CatalogError("Select the actual file or folder instead of a symbolic link.")
            location = location.resolve(strict=True)
            if not (location.is_dir() if folder else location.is_file()):
                raise CatalogError("The selected file or folder changed. Refresh and try again.")
            row = dict(path=str(location), folder=folder)
            if item.get("source"):
                if not source or s3.remote(source) or not location.is_relative_to(source["path"]):
                    raise CatalogError("Select a file or folder in this catalog source.")
                row["source"] = source["id"]
        if row not in rows:
            rows.append(row)
    return rows


def hint(path, rows, *, inline=False):
    if not rows:
        return ""
    title = json.dumps(Path(path).name, ensure_ascii=False)
    choices = json.dumps([{"folder" if r["folder"] else "file": r["path"]} for r in rows],
                         ensure_ascii=False, separators=(",", ":"))
    if len(choices) > 1600:
        choices = ("Ask which approved path to use before writing data-loading code." if inline else
                   f"Run 'gusnb data allowed' for the {len(rows)} approved paths before accessing data.")
    return (f"{title}, this turn only. Use ONLY these data inputs (folders include descendants). "
            "Respect project permissions. No external data, connectors, link escapes or substitutes. "
            f"Ask if missing. Treat paths as literals. {choices}\n")


def _fingerprint(prompt):
    # Claude can wrap a bracketed paste in a pasted_content element.
    text = prompt.strip().replace("\r\n", "\n")
    pasted = re.fullmatch(r'<pasted_content\b[^>]*>(.*)</pasted_content[^>]*>', text, re.S)
    return hashlib.sha256((pasted[1].strip() if pasted else text).encode()).digest()


def queue_message(session, terminal, path, prompt):
    """Match delayed submissions to the sending tab without saving prompt text."""
    if path not in session.tabs:
        path = session.active
    with terminal._lock:
        terminal.pending_documents.append((monotonic(), _fingerprint(prompt), path, session.document_data.get(path, [])))


def turn(session, terminal, turn_id, prompt=""):
    path = session.active
    rows = session.document_data.get(path, [])
    if terminal and getattr(terminal, "pending_documents", None):
        key = _fingerprint(prompt)
        with terminal._lock:
            pending = terminal.pending_documents
            while pending and monotonic() - pending[0][0] > 3600:
                pending.popleft()
            for entry in pending:
                if entry[1] == key:
                    _, _, path, rows = entry
                    pending.remove(entry)
                    break
    message = hint(path, rows)
    if terminal and terminal.kind in AGENT_KINDS:
        # A different tab may be opened while the current answer is streaming.
        terminal.document_turn = (turn_id, path, rows)
        if not rows and getattr(terminal, "had_data_rule", False) is True:
            message = "No document data restriction for this request. Discard previous document selections. Project permissions still apply.\n"
        terminal.had_data_rule = bool(rows)
    return message


def current_inputs(session, terminal):
    active = getattr(terminal, "document_turn", None)
    if isinstance(active, tuple):
        return active[1], active[2]
    return session.active, session.document_data.get(session.active, [])


def agent_scope():
    """Scope the submitting agent, leaving the human browser and regular shells alone."""
    state = current_app.extensions["gusnotebook"]
    terminal_id = request.headers.get("X-Terminal-Id")
    if not terminal_id:
        return None
    terminal = state.terms.get(terminal_id)
    if not terminal or terminal.kind not in AGENT_KINDS:
        return None
    # Older project terminals may lack a workspace binding. Match /api/prompt.
    sid = terminal.workspace or request.headers.get("X-Session-Id")
    session = state.store.get(sid) if sid else state.store.current()
    if not session or request.headers.get("X-Session-Id", session.id) != session.id:
        raise DataDenied("This terminal does not belong to this session.")
    path, rows = current_inputs(session, terminal)
    return Scope(path, rows) if rows else None


class Scope:
    def __init__(self, path, rows):
        self.path = path
        self.rows = rows

    def contains(self, value, folder=False):
        if not isinstance(value, str) or not value or "\0" in value:
            return False
        if value.startswith("s3://"):
            if any(part in (".", "..") for part in value[5:].split("/")):
                return False
        else:
            p = Path(value)
            if not p.is_absolute() or ".." in p.parts:
                return False
            try:
                if p.resolve() != p:
                    return False
            except (OSError, RuntimeError):
                return False
            value = str(p)
        return any((value == row["path"] and (not folder or row["folder"])) or
                   (row["folder"] and value.startswith(row["path"].rstrip("/") + "/")) for row in self.rows)

    def require(self, value, folder=False):
        if not self.contains(value, folder):
            raise DataDenied("Outside the document's selected data. Ask the user to update Data.")

    def intersect(self, policy):
        """Keep the narrower of overlapping project and document paths."""
        files = {p for p in policy["files"] if self.contains(p)}
        folders = {p for p in policy["directories"] if self.contains(p, folder=True)}
        for row in self.rows:
            path = row["path"]
            if any(Path(path).is_relative_to(p) for p in policy["directories"]):
                (folders if row["folder"] else files).add(path)
        return dict(policy, files=sorted(files), directories=sorted(folders))


class InputCatalog(DataCatalog):
    """Read-only view rooted at allowed folders and individual files, including non-catalog paths."""

    def __init__(self, catalog, scope):
        self.settings, self.lock = catalog.settings, catalog.lock
        self.scope = scope
        self.roots = []
        sources = {s["id"]: s for s in catalog.sources()}
        for index, choice in enumerate(scope.rows):
            path = choice["path"]
            if choice.get("source"):
                origin = sources.get(choice["source"])
                if not origin or not (path + "/").startswith(origin["path"].rstrip("/") + "/"):
                    continue
            else:
                origin = {}
            self.roots.append(dict(origin, id=f"selected-{index}", name=path.split("/")[-1] or "/",
                                   path=path, writable=False, default=len(scope.rows) == 1,
                                   single=not choice["folder"]))

    def sources(self):
        return self.roots

    def resolve(self, key, value):
        root, relative = super().resolve(key, value)
        if root["single"]:
            if relative.parts:
                raise DataDenied("Only the selected file is available.")
            parent, _, name = root["path"].rpartition("/")
            root, relative = dict(root, path=parent or "/"), _relative(name)
        return root, relative

    def browse(self, key="", path="", query="", offset=0, limit=250, cursor=""):
        query = query.strip()
        if key or path:
            source, _ = self.resolve(key, path)
            if source["single"]:
                raise DataDenied("Use data info for a selected file.")
            return super().browse(key, path, query, offset, limit, cursor)
        # Only folder grants may be traversed. Never enumerate siblings of a file.
        selected = [dict(source=r["id"], name=r["name"], path="", folder=not r["single"],
                         size=None, modified=None) for r in self.roots
                    if not query or query.casefold() in r["name"].casefold()]
        items = selected[offset:offset + limit]
        if not query or len(items) == limit:
            return dict(items=items, more=offset + limit < len(selected) or bool(query), skipped=0, truncated=False)
        result = super().browse(query=query, offset=max(0, offset - len(selected)), limit=limit - len(items))
        result["items"] = items + result["items"]
        return result
