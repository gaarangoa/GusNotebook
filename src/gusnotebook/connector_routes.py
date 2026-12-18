"""Connector registration, agent proposals and browser-only sign-in."""

from flask import Blueprint, current_app, jsonify, request, render_template, make_response

from .connectors import ConnectorError
from .connector_auth import secure
from .terminals import AGENT_KINDS

connector_routes = Blueprint("connectors", __name__)


def state():
    return current_app.extensions["gusnotebook"]


@connector_routes.errorhandler(ConnectorError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@connector_routes.errorhandler(OSError)
def storage_error(exc):
    return jsonify(error="Cannot save connectors in the GusNotebook state directory."), 500


def workspace():
    session = state().connectors.session(request.headers.get("X-Session-Id"))
    terminal = request.headers.get("X-Terminal-Id")
    if terminal:
        term = state().terms.get(terminal)
        if not term or not term.alive or term.workspace != session.id:
            raise ConnectorError("Terminal does not belong to this session.")
    return session


def live_chat(terminal):
    term = state().terms.get(terminal)
    return (term and term.alive and term.kind in AGENT_KINDS and term.workspace
            and term.workspace == request.headers.get("X-Session-Id"))


def body():
    value = request.get_json(silent=True)
    if not isinstance(value, dict):
        raise ConnectorError("Expected a JSON object.")
    return value


def browser():
    return request.headers.get("X-Client-Id") and not request.headers.get("X-Terminal-Id")


@connector_routes.get("/api/connectors")
def index():
    library = state().connectors
    terminal = request.headers.get("X-Terminal-Id")
    if terminal and not live_chat(terminal):
        return jsonify(connectors=[], pending=[])
    with library.lock:
        pending = [row for row in library.pending.values() if live_chat(row["terminal"])]
    rows = library.records(workspace().id)
    if terminal:
        rows = [r for r in rows if r["enabled"]]
    return jsonify(connectors=rows, pending=pending)


@connector_routes.post("/api/connectors/propose")
def propose():
    terminal = request.headers.get("X-Terminal-Id")
    if not terminal or not live_chat(terminal):
        return jsonify(error="Run this command from the agent chat handling setup."), 403
    state().connectors.propose(terminal, body())
    state().bus.publish("connectors_changed")
    return jsonify(status="Review the proposal in Chat. Only the user can confirm registration.")


@connector_routes.post("/api/connectors/setup")
def setup():
    if not browser():
        return jsonify(error="Review connector changes in GusNotebook."), 403
    data = body()
    terminal = data.get("terminal")
    if not isinstance(terminal, str) or not live_chat(terminal):
        return jsonify(error="Select a running agent chat in this session."), 409
    library = state().connectors
    action = data.get("action")
    if action == "begin":
        pending = library.begin(terminal, data.get("source"))
        result = dict(id=pending["id"], source=pending["source"])
    elif action == "approve":
        result = library.approve(terminal, data.get("id"), data.get("revision"), workspace().id)
    elif action == "cancel" and data.get("id"):
        library.cancel(terminal, data["id"])
        result = dict(status="canceled")
    else:
        raise ConnectorError("Unknown setup action.")
    state().bus.publish("connectors_changed")
    return jsonify(result)


@connector_routes.post("/api/connectors/<name>/manage")
def manage(name):
    if not browser():
        return jsonify(error="Manage connectors in the sidebar."), 403
    data = body()
    state().connectors.change(name, data.get("action"), workspace().id, share_id=data.get("share_id"))
    state().bus.publish("connectors_changed")
    return jsonify(status="ok")


@connector_routes.post("/api/connectors")
def register():
    if not browser():
        return jsonify(error="Add connectors in GusNotebook."), 403
    data = body()
    saved = state().connectors.add(data.get("name"), data.get("url"), workspace().id)
    state().bus.publish("connectors_changed")
    return jsonify(saved)


@connector_routes.post("/api/connectors/<name>/auth")
def authenticate(name):
    if not browser():
        return jsonify(error="Sign in from Connectors."), 403
    if not secure(request.url_root):
        raise ConnectorError("Open GusNotebook over HTTPS or localhost to sign in.")
    data = body()
    action = data.get("action")
    library = state().connectors
    client = request.headers["X-Client-Id"]
    if action == "token":
        library.token(name, data.get("url"), data.get("token"))
    elif action == "start":
        return jsonify(library.sign_in(name, data.get("url"), request.url_root + "connectors/callback",
                                       client, data.get("client_id")))
    elif action == "finish":
        library.finish(name, client, data)
    else:
        raise ConnectorError("Unknown authentication action.")
    state().bus.publish("connectors_changed")
    return jsonify(status="ok")


@connector_routes.get("/connectors/callback/<issuer>")
def callback(issuer):
    response = make_response(render_template("connector_callback.html"))
    response.headers["Content-Security-Policy"] = "default-src 'none'; script-src 'self'; base-uri 'none'"
    return response


@connector_routes.get("/api/connectors/activity")
def activity():
    from .document_data import agent_scope
    if agent_scope():
        return jsonify(events=[])
    return jsonify(events=list(state().connectors.history.recent(workspace(), 40)))


@connector_routes.post("/api/connectors/activity/<key>/import")
def import_result(key):
    from .app import doc_key, get_nb
    from .connector_lineage import loader
    from .document_data import agent_scope, DataDenied
    if agent_scope():
        raise DataDenied("Use the data selected for this document.")
    session = workspace()
    target = doc_key()
    if target not in session.tabs or target not in state().notebooks.paths():
        raise ConnectorError("Open a notebook in this session first.")
    event, path = state().connectors.history.snapshot(session, key)
    source, variable, context = loader(event, path)
    cell = get_nb(target).add_cell(source=source, after=body().get("after"), audit_context=context)
    return jsonify(id=cell["id"], variable=variable, notebook=target)
