"""Short-lived localhost web servers for visual HTML/SVG tabs.

Each open visual document gets a real browser origin.  That matters beyond
relative images and stylesheets: root-relative URLs, JavaScript modules,
``fetch()``, and origin-scoped browser APIs behave like they do on a normal
website instead of inheriting GusNotebook's own URL from an ``srcdoc`` iframe.

The server runs in a daemon thread inside the GusNotebook process.  It exposes
only the document's directory, injects the editor bridge into responses (never
into the file), and is explicitly stopped when the tab closes.
"""

import atexit
import html
import json
import hmac
import io
from http import HTTPStatus
from http.cookies import SimpleCookie
import mimetypes
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import paths
from .textfile import disk_version


_HEAD = re.compile(r"<head(?:\s[^>]*)?>", re.IGNORECASE)
_HTML = re.compile(r"<html(?:\s[^>]*)?>", re.IGNORECASE)
_DOCTYPE = re.compile(r"<!doctype[^>]*>", re.IGNORECASE)


def _svg_envelope(source):
    start = source.lower().find("<svg")
    if start < 0:
        return "", source, ""
    close = source.lower().rfind("</svg>")
    end = len(source) if close < start else close + len("</svg>")
    return source[:start], source[start:end], source[end:]


def _runtime_tag(config, portable=None):
    src = "/.gusnotebook/editor.js"
    if portable:
        from .portable_preview import data_url
        src = data_url(portable._runtime, "text/javascript")
        config["toolsUrl"] = data_url(portable._tools, "text/javascript")
    payload = html.escape(json.dumps(config, separators=(",", ":")), quote=True)
    return (f'<script data-gusnotebook-runtime="bridge" '
            f'data-config="{payload}" '
            f'src="{src}"></script>')


def _editable_document(source, language, nonce, parent_origin, portable=None):
    """Return a browser response with the transient editing bridge injected."""
    config = {
        "channel": "gusnotebook-markup-editor",
        "nonce": nonce,
        "mode": "svg" if language == "svg" else "html",
        "parentOrigin": parent_origin,
        "svgPrefix": "",
        "svgSuffix": "",
    }
    if language == "svg":
        prefix, body, suffix = _svg_envelope(source)
        config.update(svgPrefix=prefix, svgSuffix=suffix)
        return ("<!doctype html><html><head>" + _runtime_tag(config, portable) +
                "<style data-gusnotebook-runtime=\"style\">"
                "html,body{margin:0;min-height:100%;}"
                "svg{display:block;max-width:100%;}</style></head><body>" +
                body + "</body></html>")

    tag = _runtime_tag(config, portable)
    match = _HEAD.search(source)
    if match:
        return source[:match.end()] + tag + source[match.end():]
    match = _HTML.search(source)
    if match:
        return (source[:match.end()] + "<head>" + tag + "</head>" +
                source[match.end():])
    match = _DOCTYPE.search(source)
    if match:
        return (source[:match.end()] + "<head>" + tag + "</head>" +
                source[match.end():])
    return "<head>" + tag + "</head>" + source


class _Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class _Handler(BaseHTTPRequestHandler):
    server_version = "GusNotebookPreview/1"

    def do_GET(self):
        self.server.preview.serve(self, head_only=False)

    def do_HEAD(self):
        self.server.preview.serve(self, head_only=True)

    def log_message(self, _format, *_args):
        # Asset chatter belongs in browser devtools, not beside the app URL.
        return


class PreviewServer:
    """One localhost origin rooted at one visual document's directory."""

    def __init__(self, path, bind_host="127.0.0.1", single_port=False):
        self.path = Path(path).resolve()
        self.root = self.path.parent
        self._lock = threading.RLock()
        self._source = self.path.read_text(encoding="utf-8")
        self._language = self.path.suffix.lstrip(".").lower()
        self._access = secrets.token_urlsafe(32)
        self.virtual_host = "preview-" + secrets.token_hex(16) + ".gusnotebook.localhost" if single_port else None
        self._hosts = {"localhost", "127.0.0.1", "::1", bind_host}
        self._nonce = ""
        self._parent_origin = "*"
        self._render_serial = 0
        self._asset_generation = 1
        self._observed = {self.path: disk_version(self.path)}
        # The isolated frame and notebook use identical text range geometry.
        self._runtime = (b"(() => {\n" + (paths.static_dir() / "js/comment-ranges.js").read_bytes()
                         + (paths.static_dir() / "markup-runtime.js").read_bytes() + b"\n})();")
        self._tools = (paths.static_dir() / "markup-tools.js").read_bytes()

        self._httpd = _Server((bind_host, 0), _Handler)
        self._httpd.preview = self
        self.port = self._httpd.server_address[1]
        # Informational fallback only — never a real bind_host like "0.0.0.0".
        # Callers with a request in hand should use origin_for() instead, so
        # the origin matches whatever host the browser used to reach us.
        self.origin = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name=f"gusnb-preview-{self.port}", daemon=True)
        self._thread.start()

    def origin_for(self, host):
        """The origin as reached from `host` — the browser's own Host header."""
        parsed = urlsplit("http://" + host)
        if self.virtual_host:
            self._hosts.add(self.virtual_host)
            # *.localhost resolves to loopback in browsers. A separate hostname
            # keeps authored scripts away from the app even on one tunnel port.
            port = f":{parsed.port}" if parsed.port else ""
            return f"http://{self.virtual_host}{port}"
        self._hosts.add(parsed.hostname)
        hostname = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        return f"http://{hostname}:{self.port}"

    def render(self, source, nonce, parent_origin, host=None, *, portable=False):
        """Set the transient browser buffer and return a cache-busted URL."""
        with self._lock:
            if portable:
                # The phone may only have access to the app's one forwarded port.
                # No capability URL, new public route or change to another editor's buffer.
                from .portable_preview import PortablePreview
                document = PortablePreview(self, source).document
                return {"document": _editable_document(document, self._language, nonce, parent_origin, self),
                        "origin": self.origin_for(host), "preview_version": self.version()}
            self._source = source
            self._nonce = nonce
            self._parent_origin = parent_origin or "*"
            self._language = self.path.suffix.lstrip(".").lower()
            self._render_serial += 1
            self._observed[self.path] = disk_version(self.path)
            relative = quote(self.path.name, safe="")
            origin = self.origin_for(host) if host else self.origin
            return {
                "url": f"{origin}/{relative}?gusnb={self._render_serial}&access={self._access}",
                "origin": origin,
                "preview_version": self.version(),
            }

    def sync_saved(self, source):
        """Keep a browser save from looking like a later external asset edit."""
        with self._lock:
            self._source = source
            self._observed[self.path] = disk_version(self.path)

    def version(self):
        """A generation that changes when any already-served asset changes."""
        with self._lock:
            changed = False
            for path, seen in list(self._observed.items()):
                current = disk_version(path)
                if current != seen:
                    self._observed[path] = current
                    changed = True
            if changed:
                self._asset_generation += 1
            return str(self._asset_generation)

    def info(self, host=None):
        origin = self.origin_for(host) if host else self.origin
        return {"path": str(self.path), "origin": origin,
                "port": self.port, "preview_version": self.version()}

    def _resolve(self, raw_path):
        decoded = unquote(raw_path)
        if "\0" in decoded:
            return None
        relative = decoded.lstrip("/")
        try:
            target = (self.root / relative).resolve()
            target.relative_to(self.root)
        except (OSError, ValueError):
            return None
        if target.is_dir():
            target = (target / "index.html").resolve()
            try:
                target.relative_to(self.root)
            except ValueError:
                return None
        return target if target.is_file() else None

    @staticmethod
    def _write(handler, status, content, content_type, head_only=False):
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(content)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.end_headers()
        if not head_only:
            handler.wfile.write(content)

    def serve(self, handler, head_only=False):
        host = urlsplit("http://" + handler.headers.get("Host", "")).hostname
        if host not in self._hosts:
            self._write(handler, 400, b"Unrecognized preview host\n", "text/plain", head_only)
            return
        query = parse_qs(urlsplit(handler.path).query)
        cookie_name = f"gusnb_preview_{self.port}"
        supplied = query.get("access", [""])[0]
        if supplied and hmac.compare_digest(supplied, self._access):
            # Remove the capability from the page URL before executing scripts.
            handler.send_response(302)
            handler.send_header("Set-Cookie", f"{cookie_name}={self._access}; Path=/; HttpOnly; SameSite=Strict")
            handler.send_header("Location", urlsplit(handler.path).path + "?gusnb=" + quote(query.get("gusnb", [""])[0]))
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Referrer-Policy", "no-referrer")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        cookies = SimpleCookie()
        try:
            cookies.load(handler.headers.get("Cookie", ""))
            supplied = cookies[cookie_name].value if cookie_name in cookies else ""
        except Exception:
            supplied = ""
        if not supplied or not hmac.compare_digest(supplied, self._access):
            self._write(handler, 401, b"Open this preview from GusNotebook\n", "text/plain", head_only)
            return
        route = urlsplit(handler.path).path
        if route in {"/.gusnotebook/editor.js", "/.gusnotebook/tools.js"}:
            self._write(handler, 200, self._runtime if route.endswith("/editor.js") else self._tools,
                        "text/javascript; charset=utf-8", head_only)
            return

        target = self._resolve(route)
        if target is None:
            self._write(handler, 404, b"Not found\n",
                        "text/plain; charset=utf-8", head_only)
            return
        try:
            if target == self.path:
                with self._lock:
                    rendered = _editable_document(
                        self._source, self._language, self._nonce,
                        self._parent_origin).encode("utf-8")
                self._write(handler, 200, rendered,
                            "text/html; charset=utf-8", head_only)
                return
            content = target.read_bytes()
        except OSError:
            self._write(handler, 404, b"Not found\n",
                        "text/plain; charset=utf-8", head_only)
            return

        with self._lock:
            self._observed[target] = disk_version(target)
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if mime.startswith("text/") or mime in {
                "application/javascript", "application/json", "image/svg+xml"}:
            mime += "; charset=utf-8"
        self._write(handler, 200, content, mime, head_only)

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=2)


class PreviewPool:
    """The preview servers owned by currently open visual tabs."""

    def __init__(self):
        self._servers = {}
        self._lock = threading.RLock()
        self._bind_host = "127.0.0.1"
        self.single_port = False
        atexit.register(self.close_all)

    def set_bind_host(self, host):
        """Match the interface the main app was told to listen on."""
        self._bind_host = host

    def open(self, path):
        key = str(Path(path).resolve())
        with self._lock:
            server = self._servers.get(key)
            if server is None:
                server = PreviewServer(key, bind_host=self._bind_host, single_port=self.single_port)
                self._servers[key] = server
            return server

    def peek(self, path):
        with self._lock:
            return self._servers.get(str(Path(path).resolve()))

    def close(self, path):
        with self._lock:
            server = self._servers.pop(str(Path(path).resolve()), None)
        if server:
            server.close()
        return bool(server)

    def close_all(self):
        with self._lock:
            servers = list(self._servers.values())
            self._servers.clear()
        for server in servers:
            server.close()

    def info(self, host=None):
        with self._lock:
            servers = list(self._servers.values())
        return [server.info(host) for server in servers]

    def for_host(self, host):
        with self._lock:
            return next((server for server in self._servers.values() if server.virtual_host == host), None)


class PreviewMiddleware:
    """Route only known preview origins before the main control application.

    Uses the existing preview capability, directory boundary, and response code;
    it never forwards arbitrary URLs or grants the preview access to app APIs.
    """

    def __init__(self, app, pool):
        self.app, self.pool = app, pool

    def __call__(self, environ, start_response):
        from werkzeug.wrappers import Request, Response
        request = Request(environ)
        host = urlsplit("http://" + request.host).hostname
        if not host or host == "gusnotebook.localhost" or not host.endswith(".localhost"):
            return self.app(environ, start_response)
        server = self.pool.for_host(host)
        if server is None:
            return Response("Preview closed or unknown", status=404)(environ, start_response)
        if request.method not in {"GET", "HEAD"}:
            return Response("Method not allowed", status=405)(environ, start_response)

        class Handler:
            path = request.full_path
            headers = request.headers

            def __init__(self):
                self.status = 200
                self.response_headers = []
                self.wfile = io.BytesIO()

            def send_response(self, status):
                self.status = status

            def send_header(self, name, value):
                self.response_headers.append((name, value))

            def end_headers(self):
                pass

        handler = Handler()
        server.serve(handler, head_only=request.method == "HEAD")
        headers = handler.response_headers + [("Referrer-Policy", "no-referrer")]
        start_response(f"{handler.status} {HTTPStatus(handler.status).phrase}", headers)
        return [handler.wfile.getvalue()]
