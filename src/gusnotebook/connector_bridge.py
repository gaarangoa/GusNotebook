"""Live HTTP MCP sharing over a private Dev Tunnel.

The computer that owns the connectors opens the socket and services calls.
Only connector descriptors travel in the inventory. The remote computer owns
all session grants, agent capabilities, history and optional result snapshots.
"""

import base64
import hashlib
from http.client import HTTPException
import json
import queue
import re
import secrets
import threading
import time

from werkzeug.wrappers import Response
from simple_websocket import ConnectionClosed

from .connector_auth import ConnectorError
from .connector_relay import REQUEST_HEADERS, RESPONSE_HEADERS, forward_http
from .persistence import atomic_write


ROUTE = "/api/connectors/bridge"
HEADER = "X-GusNotebook-Connector-Bridge"
MAX_CALLS = 16
KEY = re.compile(r"[0-9a-f]{32}")
INTERVAL = 3


def _headers(values, allowed):
    if not isinstance(values, dict):
        raise ConnectorError("Invalid connector headers.")
    result = {}
    for key in allowed:
        if key in values:
            value = values[key]
            if not isinstance(value, str) or len(value) > 8192 or not value.isascii() or not value.isprintable():
                raise ConnectorError("Invalid connector header.")
            result[key] = value
    return result


def _inventory(rows):
    from .connectors import proposal
    if not isinstance(rows, list) or len(rows) > 1000:
        raise ConnectorError("Invalid connector list.")
    items = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("share_id"), str)
                or not KEY.fullmatch(row["share_id"])):
            raise ConnectorError("Invalid connector.")
        item = proposal(dict(name=row.get("name"), url=row.get("url")))
        items[item["name"]] = dict(item, share_id=row["share_id"], inherited=True,
                                  enabled=False, status="verified")
    return items


class Incoming:
    """One live provider per remote app. A disconnect invalidates every issued link."""

    def __init__(self, library):
        self.library = library
        self.socket = None
        self.items = {}
        self.pending = {}
        self.send_lock = threading.Lock()

    def _update(self, items):
        # Called with the connector library lock. Keep native connectors intact.
        if items == self.items:
            return
        self.items = items
        valid = {item["share_id"] for item in items.values()}
        links = self.library._links
        for key in list(links):
            if key[2] and key[2] not in valid:
                del links[key]
        for ref, replies in list(self.pending.values()):
            if ref not in valid:
                self._abort(replies)
        if self.library.publish:
            self.library.publish("connectors_changed")

    @staticmethod
    def _abort(replies):
        while True:
            try:
                replies.get_nowait()
            except queue.Empty:
                break
        replies.put_nowait(None)

    def close(self, socket=None):
        with self.library.lock:
            if not self.socket or (socket is not None and self.socket is not socket):
                return
            ws, self.socket = self.socket, None
            self._update({})
        if socket is None:
            try:
                ws.close()
            except (ConnectionClosed, OSError, RuntimeError):
                pass

    def serve(self, ws):
        with self.library.lock:
            if self.socket:
                ws.send('{"error":"busy"}')
                return
            self.socket = ws
        try:
            ws.send('{"ready":1}')
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                message = ws.receive(timeout=5)
                if message is None:
                    continue
                if isinstance(message, bytes):
                    # A fixed-width call ID followed by streamed bytes. Empty payload ends the stream.
                    key, value = message[:32].decode("ascii"), message[32:]
                    if len(value) > 65536:
                        break
                else:
                    value = json.loads(message)
                    if not isinstance(value, dict):
                        break
                    if "inventory" in value:
                        items = _inventory(value["inventory"])
                        with self.library.lock:
                            if self.socket is not ws:
                                return
                            self._update(items)
                        deadline = time.monotonic() + 15
                        with self.send_lock:
                            ws.send('{"accepted":true}')
                        continue
                    key = value.get("id")
                with self.library.lock:
                    if self.socket is not ws:
                        return
                    job = self.pending.get(key)
                if job:
                    try:
                        job[1].put(value, timeout=3)
                    except queue.Full:
                        self._abort(job[1])
        except (ConnectionClosed, OSError, ValueError, TypeError, RecursionError):
            pass
        finally:
            self.close(ws)

    def request(self, item, method, data, headers):
        key = secrets.token_hex(16)
        ref = item["share_id"]
        replies = queue.Queue(maxsize=32)
        with self.library.lock:
            ws = self.socket
            if not ws or self.items.get(item["name"], {}).get("share_id") != ref:
                return Response(status=503)
            if len(self.pending) >= MAX_CALLS:
                return Response(status=429)
            self.pending[key] = (ref, replies)

        def release():
            with self.library.lock:
                self.pending.pop(key, None)

        def stream():
            try:
                while True:
                    chunk = replies.get(timeout=310)
                    if not isinstance(chunk, bytes) or not chunk:
                        return
                    yield chunk
            except queue.Empty:
                return
            finally:
                release()

        try:
            payload = json.dumps(dict(id=key, connector=ref, method=method, headers=headers,
                                      data=base64.b64encode(data or b"").decode("ascii")))
            with self.send_lock:
                ws.send(payload)
            result = replies.get(timeout=310)
            if not isinstance(result, dict) or type(result.get("status")) is not int or not 200 <= result["status"] < 600:
                raise ConnectorError("Connector unavailable.")
            response = Response(stream(), status=result["status"],
                                headers=_headers(result.get("headers"), RESPONSE_HEADERS))
            response.call_on_close(release)
            return response
        except (ConnectionClosed, OSError, ValueError, queue.Empty):
            release()
            return Response(status=502)


class ConnectorForward:
    """Local client. Only verified HTTP registrations can be addressed by the peer."""

    def __init__(self, port, library):
        self.library = library
        self.port = port
        self.stopped = threading.Event()
        self.ready = threading.Event()
        self.slots = threading.BoundedSemaphore(MAX_CALLS)
        self.socket = None
        self.connected = False
        self.count = 0
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True, name="gusnb-mcp-forward")
        self.thread.start()

    def _origin(self):
        # Separate local installations, even if their connector names and URLs match.
        path = self.library.path.parent / "connector-sharing-id"
        with self.library.lock:
            if not path.exists():
                atomic_write(path, secrets.token_hex(32), mode=0o600)
            return path.read_text()

    def _available(self):
        items = {}
        for item in self.library.shareable():
            identity = json.dumps([self.origin, item["name"], item["url"]]).encode()
            items[hashlib.sha256(identity).hexdigest()[:32]] = item
        return items

    def _run(self):
        from websockets.sync.client import connect
        from websockets.exceptions import WebSocketException
        try:
            self.origin = self._origin()
            with connect(f"ws://127.0.0.1:{self.port}{ROUTE}", proxy=None, compression=None,
                         additional_headers={HEADER: "1"}, open_timeout=6, close_timeout=1,
                         max_size=46 * 1024 * 1024) as ws:
                self.socket = ws
                welcome = json.loads(ws.recv(timeout=6))
                if welcome.get("ready") != 1:
                    self.error = "Another computer is already sharing connectors with this remote app."
                    return
                next_update = 0
                last_ack = time.monotonic()
                while not self.stopped.is_set():
                    now = time.monotonic()
                    if now - last_ack > 15:
                        break
                    if now >= next_update:
                        rows = [dict(share_id=ref, name=item["name"], url=item["url"])
                                for ref, item in self._available().items()]
                        ws.send(json.dumps(dict(inventory=rows)))
                        next_update = now + INTERVAL
                    try:
                        message = json.loads(ws.recv(timeout=1))
                    except TimeoutError:
                        continue
                    if message.get("accepted") is True:
                        self.connected = True
                        self.count = len(rows)
                        last_ack = time.monotonic()
                        self.ready.set()
                    elif (isinstance(message.get("id"), str) and KEY.fullmatch(message["id"])
                          and not self.stopped.is_set()):
                        if self.slots.acquire(blocking=False):
                            threading.Thread(target=self._call, args=(message,), daemon=True).start()
                        else:
                            ws.send(json.dumps(dict(id=message["id"], status=429, headers={})))
        except (WebSocketException, OSError, ValueError, AttributeError, TypeError, RecursionError):
            pass
        finally:
            self.connected = False
            if not self.stopped.is_set() and not self.error:
                self.error = "Connector sharing unavailable. Check both app versions and retry."
            self.stopped.set()
            self.ready.set()

    def _call(self, job):
        from websockets.exceptions import WebSocketException
        response = None
        try:
            try:
                # Never honor a peer-supplied URL, agent config, authentication or command.
                item = self._available().get(job.get("connector"))
                method = job.get("method")
                if not item or method not in ("GET", "POST", "DELETE") or self.stopped.is_set():
                    raise ConnectorError("Not shared.")
                headers = _headers(job["headers"], REQUEST_HEADERS)
                data = base64.b64decode(job["data"], validate=True) if method == "POST" else None
                if data is not None and len(data) > 32 * 1024 * 1024:
                    raise ConnectorError("Request too large.")
                response = forward_http(self.library, item, method, data, headers)
                outgoing = _headers(dict(response.headers), RESPONSE_HEADERS)
            except (ValueError, TypeError, OSError, KeyError):
                if response:
                    response.close()
                response, outgoing = Response(status=403), {}
            key = job["id"]
            if self.stopped.is_set():
                return
            self.socket.send(json.dumps(dict(id=key, status=response.status_code, headers=outgoing)))
            for chunk in response.iter_encoded():
                if self.stopped.is_set():
                    return
                if chunk:
                    self.socket.send(key.encode() + chunk)
            self.socket.send(key.encode())
        except (WebSocketException, HTTPException, OSError, ValueError):
            # A broken stream must not leave the agent waiting for a response.
            # Never replay a tool call, even when the provider closed early.
            try:
                self.socket.send(json.dumps(dict(id=job["id"], status=502, headers={})))
            except (WebSocketException, OSError):
                pass
        finally:
            if response is not None:
                response.close()
            self.slots.release()

    def close(self):
        self.stopped.set()
        if self.socket:
            self.socket.close()
        self.thread.join(timeout=2)
