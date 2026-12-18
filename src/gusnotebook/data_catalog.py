"""A host-local directory catalog. Only source settings and explicit receipts persist."""

from collections import deque
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time
import uuid

from .connector_history import LIMIT
from .persistence import atomic_write
from .project_files import parent_fd, read_file
from .project_sources import file_revision, inspect_source


class CatalogError(ValueError):
    pass


def _text(value):
    if not isinstance(value, str) or "\0" in value:
        raise CatalogError("Expected text.")
    return value


def _relative(value):
    path = Path(_text(value))
    if path.is_absolute() or any(part.startswith(".") for part in path.parts):
        raise CatalogError("Use a visible path inside the source folder.")
    return path


@contextmanager
def _directory(source, folder, create=False):
    """Never create an absent mount or traverse links, including during a save."""
    mount = source.get("mount")
    if mount and not os.path.ismount(mount):
        raise CatalogError("Source is offline. Reconnect the mount.")
    with parent_fd(Path(source["path"]) / ".entry") as (root, _):
        fd = os.dup(root)
        try:
            for part in folder.parts:
                if create:
                    try:
                        os.mkdir(part, 0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)


def _entry(source, relative, info):
    folder = stat.S_ISDIR(info.st_mode)
    return dict(source=source["id"], path=str(relative), name=relative.name, folder=folder,
                size=None if folder else info.st_size, modified=info.st_mtime)


class DataCatalog:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()

    def sources(self):
        try:
            rows = json.loads(self.settings.read_text())["sources"]
            required = {"id", "path", "name", "writable", "default"}
            if not isinstance(rows, list) or not all(isinstance(row, dict) and required <= row.keys() for row in rows):
                raise ValueError()
            return rows
        except FileNotFoundError:
            return []
        except (ValueError, KeyError, TypeError):
            raise CatalogError("Cannot read the catalog settings.") from None

    def configured(self):
        # An unreadable preference file must not prevent a terminal from opening.
        try:
            return bool(self.sources())
        except (CatalogError, OSError):
            return False

    def manage(self, data):
        action = data.get("action")
        with self.lock:
            rows = self.sources()
            first_writable = not any(row["writable"] for row in rows)
            if action == "add":
                value = _text(data.get("path")).strip()
                path = Path(os.path.expanduser(value))
                if not path.is_absolute() or not path.is_dir():
                    raise CatalogError("Choose an existing folder on this computer.")
                path = path.resolve()
                if any(os.path.samefile(path, r["path"]) for r in rows if os.path.isdir(r["path"])):
                    raise CatalogError("This folder is already in the catalog.")
                item = dict(id=uuid.uuid4().hex, path=str(path), default=False)
                item["mount"] = next((str(p) for p in (path, *path.parents)
                                      if p.parent != p and os.path.ismount(p)), None)
                rows.append(item)
            else:
                item = self._source(rows, data.get("id"))
            if action == "remove":
                rows.remove(item)
            elif action in ("add", "edit"):
                name = _text(data.get("name", "")).strip() or Path(item["path"]).name or "/"
                if len(name) > 120:
                    raise CatalogError("Use a shorter source name.")
                item.update(name=name, writable=data.get("writable") is True)
                if item["writable"]:
                    with _directory(item, Path(".")):
                        if not os.access(item["path"], os.W_OK | os.X_OK):
                            raise CatalogError("Choose a writable folder or use read-only access.")
                else:
                    item["default"] = False
                if item["writable"] and (first_writable or data.get("default") is True):
                    for other in rows:
                        other["default"] = other is item
            else:
                raise CatalogError("Unknown catalog action.")
            if not any(row["default"] for row in rows):
                replacement = next((row for row in rows if row["writable"]), None)
                if replacement:
                    replacement["default"] = True
            atomic_write(self.settings, json.dumps(dict(sources=rows)), mode=0o600)
            return item

    @staticmethod
    def _source(rows, key):
        for row in rows:
            if key == row["id"] or (key == "" and row["default"]):
                return row
        raise CatalogError("Choose a catalog source." if key else "Set a writable source in Data catalog first.")

    def resolve(self, key, value):
        rows = self.sources()
        path = Path(_text(value))
        if path.is_absolute() and not key:
            matches = [row for row in rows if path.is_relative_to(row["path"])]
            if not matches:
                raise CatalogError("Path is outside the registered folders.")
            source = max(matches, key=lambda row: len(row["path"]))
            value = str(path.relative_to(source["path"]))
        else:
            source = self._source(rows, key)
        return source, _relative(value)

    def browse(self, key="", path="", query="", offset=0, limit=250):
        """One directory at a time. Only explicit searches descend into subfolders."""
        query = _text(query).strip().casefold()
        if query and not key and not path:
            queue = deque((row, Path(".")) for row in self.sources())
        else:
            queue = deque([self.resolve(key, path)])
        items, skipped, scanned, matched = [], 0, 0, 0
        more = truncated = False
        while queue and not more and not truncated:
            source, folder = queue.popleft()
            try:
                with _directory(source, folder) as fd, os.scandir(fd) as entries:
                    for entry in entries:
                        scanned += 1
                        if query and scanned > 20000:
                            truncated = True
                            break
                        if entry.name.startswith("."):
                            continue
                        try:
                            if not (entry.is_dir(follow_symlinks=False) or entry.is_file(follow_symlinks=False)):
                                continue
                            relative = folder / entry.name
                            if query and entry.is_dir(follow_symlinks=False):
                                queue.append((source, relative))
                            if query not in entry.name.casefold():
                                continue
                            matched += 1
                            if matched <= offset:
                                continue
                            if len(items) == limit:
                                more = True
                                break
                            info = entry.stat(follow_symlinks=False)
                            items.append(_entry(source, relative, info))
                        except OSError:
                            skipped += 1
            except (OSError, CatalogError):
                if not query:
                    raise CatalogError("Cannot open this folder. Check permissions and the mount.") from None
                skipped += 1
        items.sort(key=lambda item: (not item["folder"], item["name"].casefold()))
        return dict(items=items, more=more, skipped=skipped, truncated=truncated)

    def _receipt(self, path):
        key = hashlib.sha256(os.fsencode(path)).hexdigest()
        return self.settings.parent / "data-receipts" / (key + ".json")

    def info(self, key, value, session, register=False, note=""):
        source, relative = self.resolve(key, value)
        path = Path(source["path"]) / relative
        with _directory(source, relative.parent) as fd:
            info = os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise CatalogError("Choose a regular file.")
        row = _entry(source, relative, info)
        row["absolute"] = str(path)
        if path.suffix.lower() in (".csv", ".parquet"):
            try:
                meta = inspect_source(path, include_rows=True)
                row.update(columns=meta["schema"][:100], column_count=len(meta["schema"]))
                if "rows" in meta:
                    row["rows"] = meta["rows"]
            except (OSError, ValueError, ImportError, NotImplementedError):
                row["schema_error"] = "Schema unavailable"
        receipt = self._receipt(path)
        revision = file_revision(info)
        with self.lock:
            try:
                record = json.loads(receipt.read_text())
            except FileNotFoundError:
                record = {}
            if record.get("revision") != revision:
                if record:
                    row["changed"] = True
                record = {}
            if register:
                if len(_text(note)) > 512:
                    raise CatalogError("Keep the note to 512 characters.")
                record.update(registered=time.time(), revision=revision, note=note)
                atomic_write(receipt, json.dumps(record), mode=0o600)
        if record:
            row.update(registered=record["registered"], note=record.get("note", ""))
            if record.get("scope") == session.connector_scope:
                row["retrieval"] = record["retrieval"]
        return row

    def save(self, key, value, session, event, snapshot):
        """Materialize an explicitly selected, verified MCP result without replacing files."""
        relative = _relative(value)
        if relative.suffix.lower() != ".json":
            raise CatalogError("Choose a JSON filename.")
        # The app state directory may be under an OS alias such as macOS /var.
        blob = read_file(snapshot.parent.resolve() / snapshot.name, LIMIT)
        if hashlib.sha256(blob).hexdigest() != event["sha256"]:
            raise CatalogError("The saved result has changed.")
        with self.lock:
            source = self._source(self.sources(), key)
            path = Path(source["path"]) / relative
            destination, local = self.resolve("", str(path))
            if not source["writable"] or not destination["writable"]:
                raise CatalogError("This source is read-only.")
            # An independently registered nested source may be a disconnected mount.
            with _directory(destination, local.parent, create=True) as fd:
                try:
                    out = os.open(relative.name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
                except FileExistsError:
                    raise CatalogError("This file already exists. Choose another name.") from None
                created = os.fstat(out)
                try:
                    with os.fdopen(out, "wb") as stream:
                        stream.write(blob)
                        stream.flush()
                        os.fsync(stream.fileno())
                        revision = file_revision(os.fstat(stream.fileno()))
                    record = dict(registered=time.time(), scope=session.connector_scope,
                                  revision=revision, retrieval=event)
                    atomic_write(self._receipt(path), json.dumps(record), mode=0o600)
                except OSError:
                    current = os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
                    if os.path.samestat(created, current):
                        os.unlink(relative.name, dir_fd=fd)
                    raise
            return dict(absolute=str(path), source=source["id"], path=str(relative))
