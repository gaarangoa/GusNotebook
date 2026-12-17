"""Loopback MCP transport for connectors signed in through GusNotebook."""

import hmac
import re
import secrets
import threading
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request

from werkzeug.serving import make_server
from werkzeug.wrappers import Request as Incoming, Response

from .connector_auth import ConnectorError, open_request


class Relay:
    """Only short-lived per-registration capabilities go to the agent processes.
    Each request resolves the approved URL and current token on the server.
    """

    def __init__(self, library):
        self.library = library
        self.key = secrets.token_bytes(32)
        self.server = None

    def url(self, ref):
        if not self.server:
            self.server = make_server("127.0.0.1", 0, self.handle, threaded=True)
            threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1},
                             daemon=True, name="connector-relay").start()
        return f"http://127.0.0.1:{self.server.server_port}/mcp/{ref}"

    def key_for(self, ref):
        return hmac.digest(self.key, ref.encode(), "sha256").hex()

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    @Incoming.application
    def handle(self, request):
        match = re.fullmatch("/mcp/([a-f0-9]{32})", request.path)
        if (not match or request.method not in ("POST", "GET", "DELETE")
                or request.headers.get("Origin") or request.host != f"127.0.0.1:{self.server.server_port}"):
            return Response(status=403)
        ref = match[1]
        expected = "Bearer " + self.key_for(ref)
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected.encode()):
            return Response(status=403)
        request.max_content_length = 32 * 1024 * 1024
        data = request.get_data() if request.method == "POST" else None
        headers = {k: request.headers[k] for k in ("Accept", "Content-Type", "Mcp-Session-Id",
                   "MCP-Protocol-Version", "Last-Event-ID") if k in request.headers}
        try:
            token = None
            for attempt in range(2):
                url, token = self.library.access(ref, rejected=token)
                headers["Authorization"] = "Bearer " + token
                try:
                    upstream = open_request(Request(url, data, headers, method=request.method), timeout=300)
                    break
                except HTTPError as exc:
                    exc.close()
                    if exc.code == 401 and not attempt:
                        continue
                    if exc.code in (401, 403):
                        self.library.rejected(ref)
                    # Never forward upstream challenges, redirects or error pages.
                    return Response(status=exc.code if exc.code >= 400 else 502)
        except ConnectorError:
            return Response("Check sign-in in GusNotebook Connectors.", status=403)
        except (OSError, ValueError, HTTPException):
            return Response(status=502)

        def stream():
            with upstream:
                while True:
                    chunk = upstream.read1(65536)
                    if not chunk:
                        return
                    yield chunk

        outgoing = {key: upstream.headers[key] for key in ("Content-Type", "Mcp-Session-Id", "MCP-Protocol-Version")
                    if key in upstream.headers}
        response = Response(stream(), status=upstream.status, headers=outgoing)
        response.call_on_close(upstream.close)
        return response
