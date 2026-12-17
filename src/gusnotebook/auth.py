"""Authentication for the local control API and embedded terminal sockets."""

import hmac
from urllib.parse import urlsplit

from flask import jsonify, request, make_response


def install(app):
    required = app.config.get("AUTH_REQUIRED", True)
    token = app.config["AUTH_TOKEN"]
    cookie = "gusnb_" + app.config["INSTANCE_ID"]
    app.config["AUTH_COOKIE"] = cookie

    def authenticated():
        if not required:
            return True
        supplied = request.headers.get("Authorization", "")
        if supplied.startswith("Bearer "):
            supplied = supplied[7:]
        else:
            supplied = request.cookies.get(cookie, "")
        return bool(supplied) and hmac.compare_digest(supplied.encode(), token.encode())

    @app.before_request
    def protect():
        host = urlsplit(request.host_url).hostname
        if host not in app.config["ALLOWED_HOSTS"]:
            return jsonify(error="Unrecognized server host"), 400
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
            return jsonify(error="Requests must come from this app's origin"), 403
        # The local tunnel picker opens a separate remote workspace origin.
        # Permit its top-level landing page; control APIs still require same origin.
        # The OAuth return page contains no workspace data. It sends the
        # one-time code to the initiating tab for an authenticated POST.
        callback = request.endpoint == "connectors.callback" and request.method == "GET"
        landing = (request.method == "GET" and (request.path == "/" or callback)
                   and request.headers.get("Sec-Fetch-Mode") == "navigate"
                   and request.headers.get("Sec-Fetch-Dest") == "document")
        if request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"} and not landing:
            return jsonify(error="Requests must come from this app's origin"), 403
        if request.endpoint == "static" or callback:
            return None
        if request.path == "/" or request.path == "/auth":
            return None
        if not authenticated():
            return jsonify(error="Open the launch link to unlock GusNotebook",
                           code="unauthorized"), 401

    @app.post("/auth")
    def authenticate():
        if not authenticated():
            return jsonify(error="Invalid launch token"), 401
        response = make_response(jsonify(status="ok"))
        if required:
            response.set_cookie(cookie, token, httponly=True, samesite="Strict",
                                secure=request.is_secure,
                                path=request.script_root or "/")
        return response

    @app.after_request
    def headers(response):
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # Only PDF bytes may be embedded by the app's own document viewer.
        response.headers["X-Frame-Options"] = (
            "SAMEORIGIN" if request.endpoint == "notebook.api_pdf"
            and response.mimetype == "application/pdf" else "DENY")
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        return response

    return authenticated
