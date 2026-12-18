"""Loopback MCP transport for connectors signed in through GusNotebook."""

import hmac
import os
import re
import secrets
import threading
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request

from werkzeug.serving import make_server
from werkzeug.wrappers import Request as Incoming, Response

from .connector_auth import ConnectorError, open_request, bearer
from .connector_history import ResponseObserver, tool_call, decode


class Relay:
    """Only short-lived per-registration capabilities go to the agent processes.
    Each request resolves the approved URL and current token on the server.
    """

    def __init__(self, library):
        self.library = library
        self.key = secrets.token_bytes(32)
        self.server = None
        self.terminal_for = None

    def url(self, ref, kind):
        if not self.server:
            self.server = make_server("127.0.0.1", 0, self.handle, threaded=True)
            threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1},
                             daemon=True, name="connector-relay").start()
        return f"http://127.0.0.1:{self.server.server_port}/mcp/{ref}/{kind}"

    def key_for(self, ref, kind, terminal_id=None):
        # Bind each launched agent to its own turn, even for two concurrent
        # chats of the same kind with the same connector configuration.
        prefix = terminal_id + "." if terminal_id else ""
        return prefix + hmac.digest(self.key, (prefix + ref + "/" + kind).encode(), "sha256").hex()

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    @Incoming.application
    def handle(self, request):
        match = re.fullmatch("/mcp/([a-f0-9]{32})/(pi|claude|codex)", request.path)
        if (not match or request.method not in ("POST", "GET", "DELETE")
                or request.headers.get("Origin") or request.host != f"127.0.0.1:{self.server.server_port}"):
            return Response(status=403)
        grant_key, agent = match.groups()
        auth = request.headers.get("Authorization", "")
        terminal_id = auth.removeprefix("Bearer ").rpartition(".")[0]
        expected = "Bearer " + self.key_for(grant_key, agent, terminal_id)
        if not hmac.compare_digest(auth.encode(), expected.encode()):
            return Response(status=403)
        request.max_content_length = 32 * 1024 * 1024
        data = request.get_data() if request.method == "POST" else None
        try:
            item, session, grant = self.library.resolve(grant_key)
        except ConnectorError:
            return Response(status=403)
        from .document_data import current_inputs
        terminal = None
        if terminal_id:
            terminal = self.terminal_for and self.terminal_for(terminal_id)
            if not terminal or terminal.workspace != session.id or terminal.kind != agent:
                return Response(status=403)
        _, restricted = current_inputs(session, terminal)
        if "stdio" in item:
            if data:
                event = decode(data)
                if event == {"authorize": True}:
                    return Response(status=403 if restricted else 204)
                if not isinstance(event, dict) or not tool_call(event.get("call")) or not event.get("response"):
                    return Response(status=400)
                self.library.history.record(session, item, grant, agent, event["call"], event["response"])
            return Response(status=204)
        message = decode(data) if data else None
        if restricted and data and (not isinstance(message, dict) or message.get("method") not in
                                    ("initialize", "notifications/initialized", "ping", "tools/list",
                                     "prompts/list", "resources/list", "resources/templates/list")):
            return Response("External inputs are disabled by the document's Data selection.", status=403)
        call = tool_call(message)

        def record(**details):
            self.library.history.record(session, item, grant, agent, call, **details)

        headers = {k: request.headers[k] for k in REQUEST_HEADERS if k in request.headers}
        if item.get("inherited"):
            response = self.library.incoming.request(item, request.method, data, headers)
        else:
            response = forward_http(self.library, item, request.method, data, headers)
        if response.status_code >= 400:
            status = response.status_code
            record(status="sign-in needed" if getattr(response, "sign_in_needed", False) else
                   "permission denied" if status == 403 else
                   "unavailable" if status in (502, 503) else f"HTTP {status}")
            return response
        if call:
            observer = ResponseObserver(call, response.mimetype == "text/event-stream", record)
            chunks = response.response

            def observe():
                for chunk in chunks:
                    observer.feed(chunk)
                    yield chunk
                observer.finish()

            response.response = observe()
        return response


REQUEST_HEADERS = ("Accept", "Content-Type", "Mcp-Session-Id", "MCP-Protocol-Version", "Last-Event-ID")
RESPONSE_HEADERS = ("Content-Type", "Mcp-Session-Id", "MCP-Protocol-Version")


def forward_http(library, item, method, data, headers):
    """Contact only a registered endpoint and authenticate on the owning host."""
    ref = item.get("credential")
    try:
        token = None
        for attempt in range(2):
            url = item["url"]
            if ref:
                url, token = library.access(ref, rejected=token)
            elif item.get("token_env"):
                token = bearer(os.environ.get(item["token_env"]))
            if token:
                headers["Authorization"] = "Bearer " + token
            try:
                upstream = open_request(Request(url, data, headers, method=method), timeout=300)
                break
            except HTTPError as exc:
                exc.close()
                if exc.code == 401 and ref and not attempt:
                    continue
                if exc.code == 401 and ref:
                    library.rejected(ref)
                # Never forward upstream challenges, redirects or error pages.
                return Response(status=exc.code if exc.code >= 400 else 502)
    except ConnectorError:
        response = Response("Check sign-in in GusNotebook Connectors.", status=403)
        response.sign_in_needed = True
        return response
    except (OSError, ValueError, HTTPException):
        return Response(status=502)

    def stream():
        with upstream:
            while True:
                chunk = upstream.read1(65536)
                if not chunk:
                    return
                yield chunk

    outgoing = {k: upstream.headers[k] for k in RESPONSE_HEADERS if k in upstream.headers}
    response = Response(stream(), status=upstream.status, headers=outgoing)
    response.call_on_close(upstream.close)
    return response
