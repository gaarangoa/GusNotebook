"""OAuth discovery, public client registration and credential storage for HTTP MCP."""

import base64
import hashlib
import ipaddress
import json
import re
import secrets
import socket
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .persistence import atomic_write


class ConnectorError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def open_request(request, timeout=6):
    return build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout)


def secure(url):
    parts = urlsplit(url)
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in
                                       ("localhost", "127.0.0.1", "::1", "gusnotebook.localhost"))


def bearer(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]{1,16384}=*", value):
        raise ConnectorError("Enter the access token without the Bearer prefix.")
    return value


class Credentials:
    """Keep secrets out of the connector index, CLI configuration and project files."""

    def __init__(self, directory):
        self.directory = directory

    def path(self, ref):
        if not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{32}", ref):
            raise ConnectorError("Invalid connector credential reference.")
        return self.directory / (ref + ".json")

    def save(self, ref, data):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(self.path(ref), json.dumps(data), mode=0o600)

    def read(self, item):
        try:
            data = json.loads(self.path(item["credential"]).read_text(encoding="utf-8"))
            if data["resource"] == item["url"]:
                bearer(data["access_token"])
                if "expires_at" in data and not isinstance(data["expires_at"], (int, float)):
                    raise ValueError()
                return data
        except (OSError, KeyError, TypeError, ValueError):
            pass
        raise ConnectorError("Sign in again in Connectors.")

    def available(self, item):
        try:
            data = self.read(item)
        except ConnectorError:
            return False
        return bool(data.get("refresh_token")) or data.get("expires_at", float("inf")) > time.time()

    def forget(self, item):
        if item.get("credential"):
            self.path(item["credential"]).unlink(missing_ok=True)


def _endpoint(url, resource):
    """Discovery must never lead to a different local service or downgrade TLS."""
    try:
        parts = urlsplit(url)
        if (not parts.hostname or parts.username is not None or parts.fragment or not secure(url)
                or "\\" in url or not url.isascii() or not url.isprintable()):
            raise ValueError()
        if (parts.scheme, parts.netloc) != (urlsplit(resource).scheme, urlsplit(resource).netloc):
            if parts.scheme != "https":
                raise ValueError()
            addrs = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
            if not addrs or any(not ipaddress.ip_address(a[4][0]).is_global for a in addrs):
                raise ValueError()
        return url
    except (OSError, ValueError, AttributeError, TypeError):
        raise ConnectorError("The provider returned an unsupported sign-in address.") from None


def _json(url, data=None, content_type="application/json"):
    try:
        req = Request(url, data, {"Accept": "application/json", "Content-Type": content_type})
        with open_request(req) as response:
            result = json.loads(response.read(256 * 1024))
        if isinstance(result, dict):
            return result
    except HTTPError as exc:
        exc.close()
    except (OSError, HTTPException, ValueError, RecursionError):
        pass
    return {}


def _discover(resource, challenge):
    endpoint = urlsplit(resource)
    origin = f"{endpoint.scheme}://{endpoint.netloc}"
    metadata = challenge.get("resource_metadata")
    base = origin + "/.well-known/oauth-protected-resource"
    for url in ([metadata] if metadata else dict.fromkeys([base + endpoint.path, base])):
        info = _json(_endpoint(url, resource))
        if info:
            break
    servers = info.get("authorization_servers")
    if not isinstance(servers, list) or not servers:
        raise ConnectorError("No OAuth provider found. Use an access token if this server accepts one.")
    identifier = info.get("resource")
    if (not isinstance(identifier, str) or not identifier.startswith(origin)
            or not (resource.rstrip("/") + "/").startswith(identifier.rstrip("/") + "/")):
        raise ConnectorError("The sign-in information is for another MCP resource.")
    issuer = _endpoint(servers[0], resource)
    parts = urlsplit(issuer)
    if parts.query:
        raise ConnectorError("Invalid OAuth issuer.")
    base = f"{parts.scheme}://{parts.netloc}/.well-known/"
    path = parts.path.rstrip("/")
    urls = [base + "oauth-authorization-server" + path, base + "openid-configuration" + path,
            issuer.rstrip("/") + "/.well-known/openid-configuration"]
    for url in dict.fromkeys(urls):
        auth = _json(url)
        if auth:
            break
    if auth.get("issuer") != issuer:
        raise ConnectorError("Could not verify the OAuth provider.")
    methods = auth.get("code_challenge_methods_supported")
    if not isinstance(methods, list) or "S256" not in methods:
        raise ConnectorError("The provider does not advertise PKCE with S256. Use an access token.")
    scope = challenge.get("scope", "")
    scopes = info.get("scopes_supported")
    if not scope and isinstance(scopes, list) and all(isinstance(s, str) for s in scopes):
        scope = " ".join(scopes)
    return auth, scope


def authorize(resource, challenge, callback, client_id):
    """Prepare one short-lived PKCE exchange. Only the authorization URL goes to the browser."""
    auth, scope = _discover(resource, challenge)
    issuer = auth["issuer"]
    # A separate redirect URI for each issuer also guards against mix-up on
    # servers that don't implement the iss authorization response parameter.
    redirect = callback + "/" + hashlib.sha256(issuer.encode()).hexdigest()[:24]
    authorize_at = _endpoint(auth.get("authorization_endpoint"), resource)
    token_at = _endpoint(auth.get("token_endpoint"), resource)
    if not client_id and auth.get("registration_endpoint"):
        registration = _endpoint(auth["registration_endpoint"], resource)
        data = dict(client_name="GusNotebook", redirect_uris=[redirect], response_types=["code"],
                    grant_types=["authorization_code", "refresh_token"], token_endpoint_auth_method="none")
        if scope:
            data["scope"] = scope
        registered = _json(registration, json.dumps(data).encode())
        if registered.get("token_endpoint_auth_method", "none") == "none":
            client_id = registered.get("client_id")
    if not isinstance(client_id, str) or not client_id or len(client_id) > 2048 or not client_id.isprintable():
        return {"redirect": redirect}
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    state = secrets.token_urlsafe(32)
    params = dict(response_type="code", client_id=client_id, redirect_uri=redirect, state=state,
                  code_challenge=base64.urlsafe_b64encode(digest).decode().rstrip("="),
                  code_challenge_method="S256", resource=resource)
    if scope:
        params["scope"] = scope
    url = authorize_at + ("&" if "?" in authorize_at else "?") + urlencode(params)
    return dict(url=url, state=state, verifier=verifier, redirect=redirect, issuer=issuer,
                client_id=client_id, token_endpoint=token_at, resource=resource)


def exchange(flow, code=None):
    fields = {"client_id": flow["client_id"], "resource": flow["resource"]}
    if code is not None:
        fields.update(grant_type="authorization_code", code=code, code_verifier=flow["verifier"],
                      redirect_uri=flow["redirect"])
    else:
        fields.update(grant_type="refresh_token", refresh_token=flow["refresh_token"])
    url = _endpoint(flow["token_endpoint"], flow["resource"])
    result = _json(url, urlencode(fields).encode(), "application/x-www-form-urlencoded")
    if str(result.get("token_type", "")).lower() != "bearer" or not result.get("access_token"):
        raise ConnectorError("OAuth authorization failed. Sign in again.")
    data = {key: flow[key] for key in ("client_id", "resource", "token_endpoint")}
    data["access_token"] = bearer(result["access_token"])
    refresh = result.get("refresh_token", flow.get("refresh_token"))
    if isinstance(refresh, str) and refresh:
        data["refresh_token"] = refresh
    if "expires_in" in result:
        try:
            lifetime = int(result["expires_in"])
            if not 0 < lifetime <= 10**10:
                raise ValueError()
        except (ValueError, TypeError, OverflowError):
            raise ConnectorError("Invalid token expiry from the OAuth provider.") from None
        data["expires_at"] = time.time() + lifetime
    return data
