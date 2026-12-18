"""Catalog browser, CLI discovery and explicit notebook / MCP transfers."""

from pathlib import Path
import re

from flask import Blueprint, jsonify, request

from .connector_auth import ConnectorError
from .connector_lineage import loader
from .connector_routes import body, browser, state, workspace
from .data_catalog import CatalogError
from .project_files import ProjectError

data_routes = Blueprint("data_catalog", __name__, url_prefix="/api/data")


@data_routes.errorhandler(CatalogError)
@data_routes.errorhandler(ConnectorError)
@data_routes.errorhandler(ProjectError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@data_routes.errorhandler(OSError)
def unavailable(exc):
    return jsonify(error="Cannot access this file or folder. Check the mount and permissions."), 400


@data_routes.get("/sources")
def sources():
    return jsonify(sources=state().data_catalog.sources())


@data_routes.post("/sources")
def manage():
    if not browser():
        return jsonify(error="Manage sources in Data catalog."), 403
    return jsonify(state().data_catalog.manage(body()))


@data_routes.get("/list")
def browse():
    args = request.args
    limit = min(250, max(1, args.get("limit", 250, type=int)))
    offset = max(0, args.get("offset", 0, type=int))
    return jsonify(state().data_catalog.browse(args.get("source", ""), args.get("path", ""),
                                               args.get("q", ""), offset, limit))


@data_routes.get("/info")
def info():
    return jsonify(state().data_catalog.info(request.args.get("source", ""),
                                             request.args.get("path"), workspace()))


@data_routes.post("/register")
def register():
    data = body()
    return jsonify(state().data_catalog.info(data.get("source", ""), data.get("path"), workspace(),
                                             register=True, note=data.get("note", "")))


@data_routes.post("/save")
def save():
    data = body()
    session = workspace()
    key = data.get("retrieval")
    if not isinstance(key, str):
        raise CatalogError("Select a saved result.")
    event, snapshot = state().connectors.history.snapshot(session, key)
    path = data.get("path") or f'incoming/{event["connector"]}-{key}.json'
    return jsonify(state().data_catalog.save(data.get("source", ""), path, session, event, snapshot))


def file_loader(path):
    """Generate reviewable code. Never execute it or unpickle catalog files."""
    name = "data_" + re.sub("[^a-zA-Z0-9_]", "_", path.stem)[:48]
    code = f"from pathlib import Path\n{name} = Path({str(path)!r})"
    suffix = path.suffix.lower()
    reader = {".csv": "read_csv", ".tsv": "read_csv", ".parquet": "read_parquet",
              ".xlsx": "read_excel"}.get(suffix)
    if reader:
        options = ", sep='\\t'" if suffix == ".tsv" else ""
        code += f"\nimport pandas as pd\n{name} = pd.{reader}({name}{options})"
    elif suffix == ".json":
        code += f"\nimport json\n{name} = json.loads({name}.read_text(encoding='utf-8'))"
    return code, name, dict(actor="Data catalog", summary="Inserted " + path.name, note=str(path))


@data_routes.post("/insert")
def insert():
    from .app import doc_key, get_nb
    session = workspace()
    target = doc_key()
    if target not in session.tabs or target not in state().notebooks.paths():
        raise CatalogError("Open a notebook in this session first.")
    data = body()
    file = state().data_catalog.info(data.get("source", ""), data.get("path"), session)
    path = Path(file["absolute"])
    if "retrieval" in file:
        code, variable, context = loader(file["retrieval"], path)
    else:
        code, variable, context = file_loader(path)
    cell = get_nb(target).add_cell(source=code, audit_context=context)
    return jsonify(id=cell["id"], variable=variable, notebook=target)
