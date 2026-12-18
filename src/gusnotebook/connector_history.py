"""Workspace-local MCP receipts. The result body is retained only by explicit opt-in."""

import hashlib
import json
import logging
from pathlib import Path
import re
import secrets
import time

from .connector_auth import ConnectorError
from .persistence import atomic_write

LIMIT = 8 * 1024 * 1024
SENSITIVE = re.compile(r"token|password|passphrase|secret|authorization|cookie|api.?key|credential|"
                       r"patient|subject.?id|email|medical.?record|access.?key|session.?id", re.I)


def canonical(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False)


def sanitize(value, depth=0):
    if depth > 5:
        return "[omitted]"
    if isinstance(value, dict):
        return {key[:120]: "[redacted]" if SENSITIVE.search(key) else sanitize(v, depth + 1)
                for key, v in list(value.items())[:60]}
    if isinstance(value, list):
        return [sanitize(v, depth + 1) for v in value[:50]]
    if isinstance(value, str):
        if re.search(r"(?i)bearer\s+|(?:password|token|secret|api.?key)=|https?://[^/\s]+@", value):
            return "[redacted]"
        return value[:512]
    return value


def tool_call(message):
    if isinstance(message, dict) and message.get("method") == "tools/call":
        params = message.get("params")
        if (isinstance(params, dict) and isinstance(params.get("name"), str)
                and type(message.get("id")) in (str, int)):
            return message
    return None


def decode(raw):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return None


class History:
    def __init__(self, directory):
        self.directory = directory

    def record(self, session, item, grant, agent, call, response=None, status=None):
        """Never break the upstream operation when local recording fails."""
        if not call:
            return
        try:
            params = call["params"]
            args = sanitize(params.get("arguments", {}))
            if len(canonical(args)) > 8192:
                args = {"omitted": "Large query", "sha256": hashlib.sha256(canonical(args).encode()).hexdigest()}
            now = time.time()
            key = f"{int(now * 1e6):016d}-" + secrets.token_hex(12)
            folder = self.directory / session.connector_scope
            folder.mkdir(parents=True, mode=0o700, exist_ok=True)
            event = dict(id=key, at=now, session=session.id, folder=session.root, agent=agent,
                         connector=item["name"], endpoint=item.get("url") or Path(item["stdio"][0]).name,
                         tool=params["name"][:160], arguments=args, status=status or "completed", saved=False)
            if response is not None:
                if not isinstance(response, dict) or response.get("id") != call["id"]:
                    return
                result = response.get("result")
                if "error" in response or not isinstance(result, dict) or result.get("isError"):
                    event["status"] = "error"
                else:
                    blob = canonical(result)
                    event["sha256"] = hashlib.sha256(blob.encode()).hexdigest()
                    for fields in (args, result, result.get("structuredContent"), result.get("_meta")):
                        if not isinstance(fields, dict):
                            continue
                        for name, value in fields.items():
                            field = name.lower().replace("_", "").replace("-", "")
                            if isinstance(value, (str, int, float)):
                                if field in ("studyid", "datasetid", "study", "dataset"):
                                    event.setdefault("dataset", sanitize(str(value)))
                                if field in ("version", "dataversion", "datasetversion", "release"):
                                    event.setdefault("version", sanitize(str(value)))
                    if grant.get("snapshots") and len(blob) <= LIMIT:
                        atomic_write(folder / (key + ".result"), blob, mode=0o600)
                        event["saved"] = True
            atomic_write(folder / (key + ".json"), canonical(event), mode=0o600)
        except (OSError, ValueError, TypeError, RecursionError):
            logging.getLogger(__name__).warning("Could not record MCP activity")

    def recent(self, session, limit=500):
        folder = self.directory / session.connector_scope
        if not folder.is_dir():
            return
        for path in sorted(folder.glob("*.json"), reverse=True)[:limit]:
            try:
                event = decode(path.read_bytes())
                if isinstance(event, dict) and event.get("id") == path.stem:
                    yield event
            except OSError:
                continue

    def snapshot(self, session, key):
        if not re.fullmatch(r"[0-9]{16}-[0-9a-f]{24}", key):
            raise ConnectorError("Invalid retrieval ID.")
        folder = self.directory / session.connector_scope
        path = folder / (key + ".result")
        try:
            event = json.loads((folder / (key + ".json")).read_text())
            if (event["id"] != key or not event["saved"] or path.is_symlink() or path.stat().st_size > LIMIT
                    or hashlib.sha256(path.read_bytes()).hexdigest() != event["sha256"]):
                raise ValueError()
        except (OSError, ValueError, TypeError, KeyError):
            raise ConnectorError("The saved result is missing or its checksum has changed.") from None
        return event, path


class ResponseObserver:
    """Tap a single JSON-RPC response without consuming the forwarded stream."""

    def __init__(self, call, sse, record):
        self.call, self.sse, self.record = call, sse, record
        self.pending = bytearray()
        self.lines = []
        self.size = 0

    def feed(self, chunk):
        if not self.call:
            return
        self.size += len(chunk)
        if self.size > LIMIT:
            self.record(status="response too large")
            self.call = None
            return
        self.pending.extend(chunk)
        if self.sse:
            while self.call and b"\n" in self.pending:
                line, _, rest = self.pending.partition(b"\n")
                self.pending = rest
                line = line.rstrip(b"\r")
                if line.startswith(b"data:"):
                    self.lines.append(line[5:].strip())
                elif not line and self.lines:
                    self.message(b"\n".join(self.lines))
                    self.lines.clear()

    def message(self, value):
        data = decode(value)
        if isinstance(data, dict) and data.get("id") == self.call["id"]:
            self.record(response=data)
            self.call = None

    def finish(self):
        if self.call and not self.sse:
            self.message(self.pending)
        if self.call:
            self.record(status="incomplete")
            self.call = None
