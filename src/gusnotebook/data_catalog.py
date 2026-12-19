"""A host-local catalog of folders and S3 prefixes. Only source settings and explicit receipts persist."""

from collections import deque
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import threading
import time
import uuid

from . import catalog_s3 as s3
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
    if path.is_absolute() or value.startswith("s3:") or any(part.startswith(".") for part in path.parts):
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
        config = None
        if action == "add" and data.get("kind") == "s3":
            config = s3.settings(data)
            s3.check(config)
        elif action == "edit":
            existing = self._source(self.sources(), data.get("id"))
            if s3.remote(existing):
                config = s3.settings(dict(existing, profile=data.get("profile", existing["profile"]),
                                          region=data.get("region", existing["region"])))
                if any(existing[k] != v for k, v in config.items()):
                    s3.check(config)
        with self.lock:
            rows = self.sources()
            if action == "add":
                if config:
                    if any(row["path"] == config["path"] for row in rows):
                        raise CatalogError("This S3 location is already in the catalog.")
                    item = dict(config, id=uuid.uuid4().hex, default=False)
                else:
                    value = _text(data.get("path")).strip()
                    path = Path(os.path.expanduser(value))
                    if not path.is_absolute() or not path.is_dir():
                        raise CatalogError("Choose an existing folder on this computer.")
                    path = path.resolve()
                    if any(os.path.samefile(path, r["path"]) for r in rows
                           if not s3.remote(r) and os.path.isdir(r["path"])):
                        raise CatalogError("This folder is already in the catalog.")
                    item = dict(id=uuid.uuid4().hex, path=str(path), default=False)
                    item["mount"] = next((str(p) for p in (path, *path.parents)
                                          if p.parent != p and os.path.ismount(p)), None)
                rows.append(item)
            else:
                item = self._source(rows, data.get("id"))
                if config:
                    item.update(config)
            if action == "remove":
                rows.remove(item)
            elif action in ("add", "edit"):
                name = _text(data.get("name", "")).strip() or Path(item["path"]).name or "/"
                if len(name) > 120:
                    raise CatalogError("Use a shorter source name.")
                item.update(name=name, writable=data.get("writable") is True)
                if item["writable"] and not s3.remote(item):
                    with _directory(item, Path(".")):
                        if not os.access(item["path"], os.W_OK | os.X_OK):
                            raise CatalogError("Choose a writable folder or use read-only access.")
                if not item["writable"] or (s3.remote(item) and data.get("default") is False):
                    item["default"] = False
                if item["writable"] and data.get("default") is True:
                    for other in rows:
                        other["default"] = other is item
            else:
                raise CatalogError("Unknown catalog action.")
            if not any(row["default"] for row in rows):
                replacement = next((row for row in rows if row["writable"] and not s3.remote(row)), None)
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
        if value.startswith("s3://") and not key:
            uri = value.rstrip("/")
            matches = [row for row in rows if s3.remote(row) and
                       (uri == row["path"] or uri.startswith(row["path"] + "/"))]
            if not matches:
                raise CatalogError("Use a location inside a registered S3 source.")
            source = max(matches, key=lambda row: len(row["path"]))
            value = uri[len(source["path"]) + 1:]
        elif path.is_absolute() and not key:
            matches = [row for row in rows if not s3.remote(row) and path.is_relative_to(row["path"])]
            if not matches:
                raise CatalogError("Path is outside the registered folders.")
            source = max(matches, key=lambda row: len(row["path"]))
            value = str(path.relative_to(source["path"]))
        else:
            source = self._source(rows, key)
        if s3.remote(source) and ("//" in value or "." in value.split("/")):
            raise CatalogError("Invalid S3 object path.")
        return source, _relative(value)

    def browse(self, key="", path="", query="", offset=0, limit=250, cursor=""):
        """One directory at a time. Only explicit searches descend into subfolders."""
        query = _text(query).strip().casefold()
        if query and not key and not path:
            queue = deque((row, Path(".")) for row in self.sources() if not row.get("single"))
        else:
            queue = deque([self.resolve(key, path)])
        items, skipped, scanned, matched = [], 0, 0, 0
        more = truncated = cloud_limit = False
        while queue and not more and not truncated:
            source, folder = queue.popleft()
            if s3.remote(source):
                if not query:
                    return s3.browse(source, folder, limit, cursor)
                try:
                    hits, capped = s3.search(source, folder, query, offset + limit + 1)
                except s3.StorageError:
                    skipped += 1
                    continue
                cloud_limit |= capped
                start = max(0, offset - matched)
                items.extend(hits[start:start + limit - len(items)])
                matched += len(hits)
                more = matched > offset + limit
                continue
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
        return dict(items=items, more=more, skipped=skipped, truncated=truncated or (cloud_limit and not more))

    def _receipt(self, source, path):
        identity = source["endpoint"] + "\n" + path if s3.remote(source) else path
        key = hashlib.sha256(os.fsencode(identity)).hexdigest()
        return self.settings.parent / "data-receipts" / (key + ".json")

    @staticmethod
    def _local_info(source, relative, schema):
        path = Path(source["path"]) / relative
        with _directory(source, relative.parent) as fd:
            info = os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                raise CatalogError("Choose a regular file.")
        row = _entry(source, relative, info)
        row["absolute"] = str(path)
        if schema and path.suffix.lower() in (".csv", ".parquet"):
            try:
                meta = inspect_source(path, include_rows=True)
                row.update(columns=meta["schema"][:100], column_count=len(meta["schema"]))
                if "rows" in meta:
                    row["rows"] = meta["rows"]
            except (OSError, ValueError, ImportError, NotImplementedError):
                row["schema_error"] = "Schema unavailable"
        return row, file_revision(info)

    def info(self, key, value, session, register=False, note="", schema=True):
        source, relative = self.resolve(key, value)
        if s3.remote(source):
            row = s3.info(source, relative, schema)
            revision = s3.revision(row)
        else:
            row, revision = self._local_info(source, relative, schema)
        receipt = self._receipt(source, row["absolute"])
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

    def _destination(self, key, relative):
        source = self._source(self.sources(), key)
        if not relative.parts or not source["writable"]:
            raise CatalogError("Choose a filename in a writable source.")
        path = source["path"].rstrip("/") + "/" + str(relative)
        destination, local = self.resolve("", path)
        if not destination["writable"]:
            raise CatalogError("This source is read-only.")
        if s3.remote(source) and destination["id"] != source["id"]:
            raise CatalogError("Choose the more specific S3 source for this destination.")
        return destination, local, dict(absolute=path, source=source["id"], path=str(relative))

    @staticmethod
    def _write_local(destination, relative, write):
        # Use the most specific registered directory so an absent mount is never created.
        with _directory(destination, relative.parent, create=True) as fd:
            try:
                out = os.open(relative.name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=fd)
            except FileExistsError:
                raise CatalogError("This file already exists. Choose another name.") from None
            created = os.fstat(out)
            try:
                with os.fdopen(out, "wb") as stream:
                    write(stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                    return file_revision(os.fstat(stream.fileno()))
            except Exception:
                current = os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
                if os.path.samestat(created, current):
                    os.unlink(relative.name, dir_fd=fd)
                raise

    def _remember(self, destination, result, revision, session, event):
        record = dict(registered=time.time(), scope=session.connector_scope, revision=revision, retrieval=event)
        try:
            with self.lock:
                atomic_write(self._receipt(destination, result["absolute"]), json.dumps(record), mode=0o600)
        except OSError:
            raise CatalogError("The file was saved but its retrieval metadata could not be recorded.") from None

    def save(self, key, value, session, event, snapshot, *, local=None):
        """Materialize an explicitly selected, verified MCP result without replacing files."""
        relative = _relative(value)
        if relative.suffix.lower() != ".json":
            raise CatalogError("Choose a JSON filename.")
        blob = read_file(snapshot.parent.resolve() / snapshot.name, LIMIT)
        if hashlib.sha256(blob).hexdigest() != event["sha256"]:
            raise CatalogError("The saved result has changed.")
        dest, local, result = local or self._destination(key, relative)
        if s3.remote(dest):
            revision = s3.upload(dest, local, io.BytesIO(blob), len(blob))
        else:
            revision = self._write_local(dest, local, lambda stream: stream.write(blob))
        self._remember(dest, result, revision, session, event)
        return result

    def transfer(self, data, session, *, allow_upload, local=None):
        source, relative = self.resolve(data.get("source", ""), data.get("path"))
        filename = _relative(data.get("filename") or relative.name)
        dest, target, result = local or self._destination(data.get("destination", ""), filename)
        if s3.remote(dest) == s3.remote(source):
            raise CatalogError("Choose one local folder and one S3 source.")
        if s3.remote(dest) and not allow_upload:
            raise CatalogError("Confirm uploads from the catalog.")
        row = self.info(source["id"], str(relative), session, schema=False)
        if s3.remote(source):
            if data.get("etag") and data["etag"] != row["etag"]:
                raise CatalogError("The object changed. Refresh and try again.")
            revision = self._write_local(dest, target, lambda f: s3.download(source, relative, row, f))
        else:
            with _directory(source, relative.parent) as fd:
                handle = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(handle, "rb") as stream:
                    before = os.fstat(handle)
                    if not stat.S_ISREG(before.st_mode) or before.st_size != row["size"] or before.st_mtime != row["modified"]:
                        raise CatalogError("The file changed. Refresh and try again.")
                    revision = s3.upload(dest, target, stream, before.st_size)
        if "retrieval" in row:
            self._remember(dest, result, revision, session, row["retrieval"])
        return result
