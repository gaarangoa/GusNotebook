"""GusNotebook's approved MCP servers and in-chat setup requests."""

import json
import os
import re
import secrets
import sys
from pathlib import Path
import threading
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, parse_http_list, parse_keqv_list

from . import connector_auth as auth
from .connector_auth import ConnectorError, open_request
from .connector_relay import Relay
from .connector_bridge import Incoming
from .connector_history import History
from .persistence import atomic_write


def website(value):
    """Only public, literal URLs belong in transcripts and launch arguments."""
    message = "Enter an HTTP or HTTPS URL without credentials, query parameters or fragments."
    if (not isinstance(value, str) or not 1 <= len(value) <= 2048 or not value.isascii()
            or any(c.isspace() or not c.isprintable() or c in '\\?#`$<>"{}' for c in value)):
        raise ConnectorError(message)
    try:
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname or url.port == 0
                or url.username is not None or "%" in url.netloc):
            raise ValueError()
    except ValueError:
        raise ConnectorError(message) from None
    return value


def proposal(body):
    name = body.get("name")
    if not isinstance(name, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,39}", name):
        raise ConnectorError("Use a short lowercase name starting with a letter, e.g. research-docs.")
    item = {"name": name}
    if body.get("stdio") is not None:
        args = body["stdio"]
        if (body.get("url") or body.get("bearer") or not isinstance(args, list) or not 1 <= len(args) <= 32
                or not all(isinstance(v, str) and v.isprintable() and 0 < len(v) <= 512 for v in args)
                or args[0].startswith("-") or any("${" in v for v in args)):
            raise ConnectorError("Supply one executable and separate literal arguments without credentials.")
        for arg in args:
            if re.search(r"(?i)(?:^|[\s=-])(?:api[-_]?key|password|token|secret|authorization|bearer)(?:$|[\s:=])", arg):
                raise ConnectorError("Keep credentials out of command arguments. Use the server's environment instead.")
            if arg.startswith(("http://", "https://")):
                website(arg)
        item["stdio"] = args
    else:
        item["url"] = website(body.get("url"))
        if body.get("bearer"):
            if not auth.secure(item["url"]):
                raise ConnectorError("Use HTTPS or loopback for bearer authentication.")
            item["token_env"] = "GUSNB_MCP_" + name.upper().replace("-", "_") + "_TOKEN"
    return item


def _response(stream, message_id):
    # Streamable HTTP can return a JSON object or leave an SSE stream open.
    limit = 4 * 1024 * 1024 if message_id == 2 else 512 * 1024
    if stream.headers.get_content_type() == "text/event-stream":
        data = []
        while limit > 0:
            line = stream.readline(limit)
            if not line:
                break
            limit -= len(line)
            if line.startswith(b"data:"):
                data.append(line[5:].strip())
            if not line.strip() and data:
                message = json.loads(b"\n".join(data))
                if isinstance(message, dict) and message.get("id") == message_id:
                    return message
                data = []
        raise ValueError()
    return json.loads(stream.read(limit))


def check(item, token=None, challenge=None):
    """Verify initialization and tool discovery without calling tools or running commands."""
    if "stdio" in item:
        return "registered"
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if token is None and item.get("token_env"):
        token = os.environ.get(item["token_env"])
        if not token:
            return "missing-token"
    if token is not None:
        if not auth.secure(item["url"]):
            raise ConnectorError("Use HTTPS or loopback for authentication.")
        headers["Authorization"] = "Bearer " + auth.bearer(token)

    def send(method, message_id=None, **params):
        body = dict(jsonrpc="2.0", method=method, params=params)
        if message_id:
            body["id"] = message_id
        with open_request(Request(item["url"], json.dumps(body).encode(), headers)) as response:
            if response.headers.get("Mcp-Session-Id"):
                headers["Mcp-Session-Id"] = response.headers["Mcp-Session-Id"]
            if not message_id:
                return
            data = _response(response, message_id)
        if (not isinstance(data, dict) or data.get("id") != message_id or data.get("jsonrpc") != "2.0"
                or not isinstance(data.get("result"), dict)):
            raise ValueError()
        return data["result"]

    try:
        result = send("initialize", 1, protocolVersion="2025-11-25", capabilities={},
                      clientInfo={"name": "gusnotebook", "version": "1"})
        if (not isinstance(result.get("serverInfo"), dict) or not isinstance(result.get("protocolVersion"), str)
                or not isinstance(result.get("capabilities"), dict)):
            raise ValueError()
        headers["MCP-Protocol-Version"] = result["protocolVersion"]
        if "tools" in result["capabilities"]:
            send("notifications/initialized")
            if not isinstance(send("tools/list", 2).get("tools"), list):
                raise ValueError()
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            if challenge is not None:
                value = exc.headers.get("WWW-Authenticate", "")
                if value.lower().startswith("bearer "):
                    try:
                        challenge.update(parse_keqv_list(parse_http_list(value[7:])))
                    except ValueError:
                        pass
            return "forbidden" if exc.code == 403 else "auth-required"
        raise ConnectorError(f"HTTP {exc.code}. Check the MCP endpoint.") from None
    except (OSError, HTTPException):
        raise ConnectorError("Could not reach this server from GusNotebook. Check its URL and network.") from None
    except (ValueError, RecursionError):
        raise ConnectorError("Expected a Streamable HTTP MCP endpoint. For a setup page, choose an agent.") from None
    finally:
        if "Mcp-Session-Id" in headers:
            try:
                with open_request(Request(item["url"], headers=headers, method="DELETE"), timeout=2):
                    pass
            except HTTPError as exc:
                exc.close()
            except (OSError, HTTPException, ValueError):
                pass
    return "verified"


def server_id(item):
    return "gusnb_" + item["name"].replace("-", "_")


def server_config(item, kind):
    if "stdio" in item:
        config = {"command": item["stdio"][0], "args": item["stdio"][1:]}
    else:
        config = {"url": item["url"]}
        if item.get("token_env"):
            if kind == "codex":
                config["bearer_token_env_var"] = item["token_env"]
            else:
                config["headers"] = {"Authorization": "Bearer ${" + item["token_env"] + "}"}
    if kind == "claude":
        config["type"] = "stdio" if "stdio" in item else "http"
    if kind == "pi":
        config["exposure"] = "deferred"
        config["description"] = item["name"]
    return config


def launch_args(kind, servers):
    if kind == "claude" and servers:
        return ["--mcp-config", json.dumps({"mcpServers": servers})]
    args = []
    if kind == "codex":
        for name, config in servers.items():
            for key, value in config.items():
                args.extend(["-c", f"mcp_servers.{name}.{key}=" + json.dumps(value, ensure_ascii=False)])
    return args


class Connectors:
    """One library per app state directory. Proposals live only as long as their chat."""
    def __init__(self, path, publish=None, store=None):
        self.path = path
        self.store = store
        self.lock = threading.RLock()
        self.pending = {}
        self.flows = {}
        # Relay URLs live for this process only. Store session preferences on
        # disk without having to rewrite the library when a new agent starts.
        self._links = {}
        self.credentials = auth.Credentials(path.parent / "connector-credentials")
        self.relay = Relay(self)
        self.incoming = Incoming(self)
        self.history = History(path.parent / "connector-history")
        self.refresh_lock = threading.Lock()
        self.publish = publish

    def _load(self):
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(rows, dict):
                raise ValueError()
            for name, row in rows.items():
                if not isinstance(row, dict) or not isinstance(row.get("enabled"), bool):
                    raise ValueError()
                item = proposal(dict(row, bearer=bool(row.get("token_env"))))
                grants = row.get("workspaces", {})
                if not isinstance(grants, dict) or any(
                        not isinstance(g, dict) or not isinstance(g.get("enabled", True), bool)
                        or not isinstance(g.get("snapshots", False), bool) for g in grants.values()):
                    raise ValueError()
                if "credential" in row:
                    self.credentials.path(row["credential"])
                    if row.get("auth") not in ("oauth", "token") or not auth.secure(item["url"]):
                        raise ValueError()
                if (name != item["name"] or row.get("token_env") != item.get("token_env")
                        or row.get("status") not in ("verified", "registered", "missing-token", "auth-required", "forbidden", "failed")):
                    raise ValueError()
            return rows
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, OSError):
            raise ConnectorError("Cannot read connectors.json. Check the GusNotebook state directory.") from None

    def _save(self, rows):
        atomic_write(self.path, json.dumps(rows, indent=2) + "\n", mode=0o600)

    def session(self, workspace=None):
        session = self.store and (self.store.get(workspace) if workspace else self.store.current())
        if not session:
            raise ConnectorError("Choose an existing session.")
        return session

    def _new(self, item, status, workspace):
        self.session(workspace)
        return dict(item, enabled=True, status=status, workspaces={})

    @staticmethod
    def _enabled(item, scope):
        # Previous releases stored a global enabled flag. Honor an explicit
        # global disable until the user opts back in for an individual session.
        grant = item.get("workspaces", {}).get(scope)
        return item["enabled"] if grant is None else grant.get("enabled", True)

    def shareable(self):
        """Export this computer's HTTP library only, independent of any session."""
        with self.lock:
            return [item for item in self._load().values()
                    if item.get("url") and item["enabled"] and item["status"] == "verified"
                    and (not item.get("credential") or self.credentials.available(item))
                    and (not item.get("token_env") or os.environ.get(item["token_env"]))]

    def _visible(self, session):
        rows = self._load()
        ids = {server_id(item) for item in rows.values()}
        endpoints = {item.get("url") for item in rows.values()}
        for name, item in self.incoming.items.items():
            if server_id(item) in ids or item["url"] in endpoints:
                continue
            pref = session.inherited_connectors.get(item["share_id"])
            grants = {session.connector_scope: pref} if pref else {}
            rows[name] = dict(item, workspaces=grants)
        return rows

    def _granted(self, workspace):
        session = self.session(workspace)
        scope = session.connector_scope
        for item in self._visible(session).values():
            if not self._enabled(item, scope) or item["status"] not in ("verified", "registered"):
                continue
            if item.get("credential") and not self.credentials.available(item):
                continue
            if item.get("token_env") and not os.environ.get(item["token_env"]):
                continue
            link = (scope, item["name"], item.get("share_id"))
            if link not in self._links:
                self._links[link] = secrets.token_hex(16)
            yield item, self._links[link]

    def resolve(self, key):
        with self.lock:
            for (scope, name, share_id), link in self._links.items():
                if link != key:
                    continue
                session = next((s for s in self.store.all() if s.connector_scope == scope), None)
                item = self._visible(session).get(name) if session else None
                if (item and item.get("share_id") == share_id and self._enabled(item, scope)
                        and item["status"] in ("verified", "registered")):
                    return item, session, item.get("workspaces", {}).get(scope, {})
                break
        raise ConnectorError("This session no longer has access to the connector.")

    def environment(self, kind, workspace=None, terminal_id=None):
        with self.lock:
            return {"GUSNB_LINK_" + key.upper(): self.relay.key_for(key, kind, terminal_id)
                    for _, key in self._granted(workspace)}

    def servers(self, kind, workspace=None):
        with self.lock:
            servers = {}
            for item, key in self._granted(workspace):
                env = "GUSNB_LINK_" + key.upper()
                url = self.relay.url(key, kind)
                if "stdio" in item:
                    bridge = Path(__file__).with_name("connector_stdio.py")
                    item = dict(item, stdio=[sys.executable, "-I", "-u", str(bridge), url, env, *item["stdio"]])
                else:
                    item = dict(item, url=url, token_env=env)
                servers[server_id(item)] = server_config(item, kind)
            return servers

    def records(self, workspace=None):
        session = self.session(workspace)
        scope = session.connector_scope
        with self.lock:
            rows = list(self._visible(session).values())
            for item in rows:
                item["enabled"] = self._enabled(item, scope)
                grant = item.pop("workspaces", {}).get(scope, {})
                item["snapshots"] = item["enabled"] and grant.get("snapshots", False)
                if item.get("credential"):
                    if not self.credentials.available(item):
                        item["status"] = "auth-required"
                    del item["credential"]
                elif item.get("token_env") and not os.environ.get(item["token_env"]):
                    item["status"] = "missing-token"
            return rows

    def begin(self, terminal, source):
        with self.lock:
            if terminal in self.pending:
                raise ConnectorError("Finish or cancel this chat's current setup first.")
            request = dict(terminal=terminal, id=secrets.token_hex(8), source=website(source))
            self.pending[terminal] = request
            return request

    def _request(self, terminal, request_id):
        pending = self.pending.get(terminal)
        if not pending or request_id != pending["id"]:
            raise ConnectorError("This setup is no longer active in this chat.")
        return pending

    def propose(self, terminal, body):
        with self.lock:
            request = self._request(terminal, body.get("id"))
            item = proposal(body)
            self._unique(item, self._load())
            self.pending[terminal] = dict(request, item=item, revision=secrets.token_hex(8))

    def _unique(self, item, rows):
        for row in rows.values():
            if server_id(row) == server_id(item):
                raise ConnectorError("A connector with this name already exists. Use another name.")
            if row.get("url", row.get("stdio")) == item.get("url", item.get("stdio")):
                raise ConnectorError("This server is already registered as " + row["name"] + ".")

    def approve(self, terminal, request_id, revision, workspace=None):
        with self.lock:
            request = self._request(terminal, request_id)
            if not revision or request.get("revision") != revision:
                raise ConnectorError("The proposal changed. Review it again.")
            item = request["item"]
        status = check(item)
        with self.lock:
            if self._request(terminal, request_id) is not request:
                raise ConnectorError("The proposal changed. Review it again.")
            rows = self._load()
            self._unique(item, rows)
            saved = self._new(item, status, workspace)
            rows[item["name"]] = saved
            self._save(rows)
            del self.pending[terminal]
            return dict(item, status=status, enabled=True, snapshots=False)

    def cancel(self, terminal, request_id=None):
        with self.lock:
            if request_id:
                self._request(terminal, request_id)
            self.pending.pop(terminal, None)

    def add(self, name, url, workspace=None):
        item = proposal({"name": name, "url": url})
        with self.lock:
            self._unique(item, self._load())
        saved = self._new(item, check(item), workspace)
        with self.lock:
            rows = self._load()
            self._unique(item, rows)
            rows[name] = saved
            self._save(rows)
        return dict(item, status=saved["status"], enabled=True, snapshots=False)

    def _target(self, name, url):
        with self.lock:
            item = self._load().get(name)
            if not item or not url or item.get("url") != url:
                raise ConnectorError("Connector changed. Reopen it and try again.")
            if not auth.secure(url):
                raise ConnectorError("Sign-in requires an HTTPS or loopback MCP endpoint.")
            return item

    def _connect(self, item, data, method):
        if check(item, data["access_token"]) != "verified":
            raise ConnectorError("The server rejected these credentials. Check access and try again.")
        with self.lock:
            rows = self._load()
            name = item["name"]
            if rows.get(name) != item:
                raise ConnectorError("Connector changed. Reopen it and try again.")
            ref = secrets.token_hex(16)
            rows[name] = dict(name=name, url=item["url"], enabled=item["enabled"], workspaces=item.get("workspaces", {}),
                              credential=ref, auth=method, status="verified")
            self.credentials.save(ref, data)
            try:
                self._save(rows)
            except Exception:
                self.credentials.forget(rows[name])
                raise
            self.credentials.forget(item)
            self.flows.pop(name, None)

    def token(self, name, url, token):
        item = self._target(name, url)
        self._connect(item, {"resource": url, "access_token": auth.bearer(token)}, "token")

    def sign_in(self, name, url, callback, client, client_id):
        item = self._target(name, url)
        challenge = {}
        check({"url": url}, challenge=challenge)
        flow = auth.authorize(url, challenge, callback, client_id)
        if not flow.get("url"):
            return flow
        with self.lock:
            self.flows[name] = dict(flow, deadline=time.monotonic() + 600, client=client, item=item)
        return {"url": flow["url"], "state": flow["state"]}

    def finish(self, name, client, body):
        with self.lock:
            flow = self.flows.get(name)
            if (not flow or flow["deadline"] < time.monotonic() or client != flow["client"]
                    or body.get("state") != flow["state"] or body.get("redirect") != flow["redirect"]
                    or body.get("iss") not in (None, flow["issuer"])):
                raise ConnectorError("Invalid or expired sign-in. Start again in Connectors.")
            del self.flows[name]
        code = body.get("code")
        if not isinstance(code, str) or not code or len(code) > 8192 or body.get("error"):
            raise ConnectorError("Sign-in was canceled. You can try again.")
        self._connect(flow["item"], auth.exchange(flow, code), "oauth")

    def _by_ref(self, ref):
        with self.lock:
            for item in self._load().values():
                if item.get("credential") == ref and item["status"] == "verified":
                    return item
        raise ConnectorError("Connector unavailable.")

    def rejected(self, ref):
        with self.lock:
            item = self._by_ref(ref)
            rows = self._load()
            rows[item["name"]]["status"] = "auth-required"
            self._save(rows)
        if self.publish:
            self.publish("connectors_changed")

    def access(self, ref, rejected=None):
        # Serialize refresh token rotation, but never hold the registry lock during I/O.
        with self.refresh_lock:
            item = self._by_ref(ref)
            data = self.credentials.read(item)
            if (data.get("expires_at", float("inf")) <= time.time() + 30
                    or rejected == data["access_token"]):
                if not data.get("refresh_token"):
                    if rejected or data.get("expires_at", 0) <= time.time():
                        self.rejected(ref)
                        raise ConnectorError("Sign in again.")
                else:
                    try:
                        data = auth.exchange(data)
                    except ConnectorError:
                        self.rejected(ref)
                        raise
                    with self.lock:
                        self._by_ref(ref)
                        self.credentials.save(ref, data)
            return item["url"], data["access_token"]

    def change(self, name, action, workspace=None, share_id=None):
        with self.lock:
            if share_id is not None:
                session = self.session(workspace)
                current = self._visible(session).get(name)
                if not current or not current.get("inherited") or current["share_id"] != share_id:
                    raise ConnectorError("This inherited connector is no longer available.")
                if action == "disable":
                    grant = None
                elif action == "enable":
                    grant = dict(session.inherited_connectors.get(share_id, {}), enabled=True)
                elif action in ("save-results", "metadata-only") and share_id in session.inherited_connectors:
                    grant = dict(enabled=True, snapshots=action == "save-results")
                else:
                    raise ConnectorError("Manage the original connector on the sharing computer.")
                self.store.set_inherited_connector(session, share_id, grant)
                if not grant:
                    self._links.pop((session.connector_scope, name, share_id), None)
                return
            rows = self._load()
            item = rows.get(name)
            if not item:
                raise ConnectorError("Connector no longer exists.")
            if action in ("enable", "disable", "save-results", "metadata-only"):
                scope = self.session(workspace).connector_scope
                grants = item.setdefault("workspaces", {})
                if action == "disable":
                    grants[scope] = {"enabled": False}
                elif action == "enable":
                    grants.setdefault(scope, {})["enabled"] = True
                elif self._enabled(item, scope):
                    grants.setdefault(scope, {})["snapshots"] = action == "save-results"
                else:
                    raise ConnectorError("Enable this connector in this session first.")
            elif action == "remove":
                del rows[name]
            elif action == "disconnect" and item.get("credential"):
                rows[name] = dict(name=name, url=item["url"], enabled=item["enabled"], workspaces=item.get("workspaces", {}), status="auth-required")
            elif action != "check":
                raise ConnectorError("Unknown connector action.")
            if action != "check":
                self._save(rows)
                self.flows.pop(name, None)
                if action == "disable":
                    self._links.pop((scope, name, None), None)
                if action in ("remove", "disconnect"):
                    self._links = {pair: key for pair, key in self._links.items() if pair[1] != name}
                    self.credentials.forget(item)
                return
        try:
            token = None
            if item.get("credential"):
                if item["status"] == "verified":
                    token = self.access(item["credential"])[1]
                else:
                    token = self.credentials.read(item)["access_token"]
            status = check(item, token)
            failure = None
        except ConnectorError as exc:
            status, failure = "failed", str(exc)
        with self.lock:
            rows = self._load()
            if rows.get(name) != item:
                if rows.get(name, {}).get("status") == "auth-required":
                    raise ConnectorError("Sign in again in Connectors.")
                raise ConnectorError("The connector changed while checking it.")
            if status == "forbidden" and item["status"] == "verified":
                # Discovery may be denied even though other operations still work.
                failure = "Permission denied during discovery. Existing access was kept."
                status = "verified"
            rows[name]["status"] = status
            if failure:
                rows[name]["error"] = failure
            else:
                rows[name].pop("error", None)
            self._save(rows)
