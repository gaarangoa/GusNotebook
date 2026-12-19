"""Catalog browser, CLI discovery and explicit notebook / MCP transfers."""

from pathlib import Path
import re

from flask import Blueprint, jsonify, request

from . import catalog_s3 as s3
from . import document_data as access, session_layout
from .connector_auth import ConnectorError
from .connector_lineage import loader
from .connector_routes import body, browser, state, workspace
from .data_catalog import CatalogError
from .project_files import ProjectError

data_routes = Blueprint("data_catalog", __name__, url_prefix="/api/data")


@data_routes.errorhandler(s3.StorageError)
@data_routes.errorhandler(CatalogError)
@data_routes.errorhandler(ConnectorError)
@data_routes.errorhandler(ProjectError)
def invalid(exc):
    return jsonify(error=str(exc)), 400


@data_routes.errorhandler(OSError)
def unavailable(exc):
    return jsonify(error="Cannot access this file or folder. Check the mount and permissions."), 400


@data_routes.app_errorhandler(access.DataDenied)
def forbidden(exc):
    return jsonify(error=str(exc)), 403


def catalog_view():
    scope = access.agent_scope()
    catalog = state().data_catalog
    return access.InputCatalog(catalog, scope) if scope else catalog


@data_routes.route("/document", methods=["GET", "POST"])
def document_inputs():
    if not browser():
        raise access.DataDenied("Choose data in the document toolbar.")
    session = workspace()
    path = access.document(session, request.args.get("path"))
    current = session.document_data.get(path, [])
    if request.method == "GET" and request.args.get("count") == "1":
        return jsonify(count=len(current))
    if request.method == "POST":
        inputs = access.validate(state().data_catalog, body().get("inputs"), current)
        try:
            state().store.set_document_data(session.id, path, inputs)
        except ValueError as exc:
            raise CatalogError(str(exc)) from exc
        current = inputs
        state().bus.publish("document_data_changed", session=session.id, path=path)
    return jsonify(inputs=current)


@data_routes.get("/allowed")
def allowed():
    session = workspace()
    terminal_id = request.headers.get("X-Terminal-Id")
    _, inputs = access.current_inputs(session, state().terms.get(terminal_id) if terminal_id else None)
    offset = max(0, request.args.get("offset", 0, type=int))
    return jsonify(inputs=inputs[offset:offset + 20], next_offset=offset + 20 if len(inputs) > offset + 20 else None)


@data_routes.route("/output", methods=["GET", "POST"])
def session_output():
    session = workspace()
    if request.method == "GET":
        return jsonify(session_layout.describe(session))
    data = body()
    scope = access.agent_scope()
    source = data.get("source")
    if source is not None and not isinstance(source, str):
        raise CatalogError("Give a catalog file path.")
    if scope and source:
        scope.require(source)
    if scope and data.get("kind") == "standardized":
        raise access.DataDenied("Shared writes are unavailable while document inputs are restricted.")
    path = session_layout.output(session, state().data_catalog, data.get("kind"), data.get("filename"), source)
    return jsonify(path=str(path))


def raw_destination(session, filename):
    if isinstance(filename, str) and filename.startswith("raw/"):
        filename = filename[4:]
    path = session_layout.output(session, state().data_catalog, "raw", filename)
    return ({"path": str(path.parent), "kind": "local"}, Path(path.name),
            dict(absolute=str(path), path=path.name, source=None))


@data_routes.get("/sources")
def sources():
    return jsonify(sources=catalog_view().sources())


@data_routes.post("/sources")
def manage():
    if not browser():
        return jsonify(error="Manage sources in Data catalog."), 403
    return jsonify(state().data_catalog.manage(body()))


@data_routes.get("/profiles")
def profiles():
    if not browser():
        return jsonify(error="Select the AWS profile in Data catalog."), 403
    return jsonify(profiles=s3.profiles())


@data_routes.post("/check")
def check():
    if not browser():
        return jsonify(error="Test connections in Data catalog."), 403
    s3.check(s3.settings(body()))
    return jsonify(status="connected")


@data_routes.post("/transfer")
def transfer():
    if access.agent_scope():
        raise access.DataDenied("Catalog changes and transfers require the user while document data is restricted.")
    data = body()
    session = workspace()
    local = None
    if not data.get("destination") or request.headers.get("X-Terminal-Id"):
        source, item = state().data_catalog.resolve(data.get("source", ""), data.get("path"))
        if not s3.remote(source):
            raise CatalogError("Choose an S3 object to download.")
        local = raw_destination(session, data.get("filename") or item.name)
    return jsonify(state().data_catalog.transfer(data, session, allow_upload=browser(), local=local))


@data_routes.get("/list")
def browse():
    args = request.args
    limit = min(250, max(1, args.get("limit", 250, type=int)))
    offset = max(0, args.get("offset", 0, type=int))
    return jsonify(catalog_view().browse(args.get("source", ""), args.get("path", ""),
                                               args.get("q", ""), offset, limit, args.get("cursor", "")))


@data_routes.get("/info")
def info():
    return jsonify(catalog_view().info(request.args.get("source", ""),
                                             request.args.get("path"), workspace()))


@data_routes.post("/register")
def register():
    if access.agent_scope():
        raise access.DataDenied("Catalog changes and transfers require the user while document data is restricted.")
    data = body()
    return jsonify(state().data_catalog.info(data.get("source", ""), data.get("path"), workspace(),
                                             register=True, note=data.get("note", "")))


@data_routes.post("/save")
def save():
    if access.agent_scope():
        raise access.DataDenied("Catalog changes and transfers require the user while document data is restricted.")
    data = body()
    session = workspace()
    key = data.get("retrieval")
    if not isinstance(key, str):
        raise CatalogError("Select a saved result.")
    event, snapshot = state().connectors.history.snapshot(session, key)
    name = f'{event["connector"]}-{key}.json'
    session_raw = not data.get("source") or request.headers.get("X-Terminal-Id")
    path = data.get("path") or (name if session_raw else "incoming/" + name)
    local = raw_destination(session, path) if session_raw else None
    return jsonify(state().data_catalog.save(data.get("source", ""), path, session, event, snapshot, local=local))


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


def cloud_loader(source, file):
    """Standalone cell. Resolve temporary credentials in the kernel at execution time."""
    from urllib.parse import urlsplit

    relative = Path(file["path"])
    target = s3.location(source, relative)
    name = "data_" + re.sub("[^a-zA-Z0-9_]", "_", relative.stem)[:48]
    context = dict(actor="Data catalog", summary="Inserted " + file["name"], note=file["absolute"])
    session = f"Session(profile_name={source['profile'] or None!r}, region_name={source['region'] or None!r})"
    suffix = relative.suffix.lower()
    if suffix == ".parquet" and "retrieval" not in file:
        # Return a lazy Parquet reader. The user can select columns or iterate batches.
        endpoint = urlsplit(source["endpoint"])
        custom = f",\n    scheme={endpoint.scheme!r}, endpoint_override={endpoint.netloc!r}" if endpoint.netloc else ""
        region = "_aws.region_name or 'us-east-1'" if custom else f"fs.resolve_s3_region({target['Bucket']!r})"
        if source["region"]:
            region = repr(source["region"])
        code = f"""from boto3 import Session
import pyarrow.fs as fs
import pyarrow.parquet as pq
_aws = {session}
_auth = _aws.get_credentials().get_frozen_credentials()
_store = fs.S3FileSystem(
    access_key=_auth.access_key, secret_key=_auth.secret_key, session_token=_auth.token,
    region={region}{custom})
del _auth
{name} = pq.ParquetFile({file['absolute'][5:]!r}, filesystem=_store)
{name}.schema_arrow"""
        return code, name, context
    if suffix not in (".csv", ".tsv", ".json", ".xlsx") and "retrieval" not in file:
        return f"{name} = {file['absolute']!r}", name, context
    style = "path" if source["endpoint"] else "auto"
    code = f"""from boto3 import Session
from botocore.config import Config
from contextlib import closing
_s3 = {session}.client(
    "s3", endpoint_url={source["endpoint"] or None!r},
    config=Config(ignore_configured_endpoint_urls=True, s3={{"addressing_style": {style!r}}}))
with closing(_s3.get_object(Bucket={target["Bucket"]!r}, Key={target["Key"]!r}, IfMatch={file["etag"]!r})["Body"]) as _body:
"""
    if "retrieval" in file:
        return loader(file["retrieval"], None, read_code=code + "    _mcp_bytes = _body.read()")
    if suffix == ".json":
        code = "import json\n" + code + f"    {name} = json.load(_body)"
    elif suffix == ".xlsx":
        code = "from io import BytesIO\nimport pandas as pd\n" + code + f"    {name} = pd.read_excel(BytesIO(_body.read()))"
    else:
        options = ", sep='\\t'" if suffix == ".tsv" else ""
        code = "import pandas as pd\n" + code + f"    {name} = pd.read_csv(_body{options})"
    return code, name, context


@data_routes.post("/insert")
def insert():
    from .app import doc_key, get_nb
    session = workspace()
    scope = access.agent_scope()
    target = scope.path if scope and not request.args.get("notebook") else doc_key()
    if scope and target != scope.path:
        raise access.DataDenied("Use the current document for this data selection.")
    if target not in session.tabs or target not in state().notebooks.paths():
        raise CatalogError("Open a notebook in this session first.")
    data = body()
    catalog = catalog_view()
    file = catalog.info(data.get("source", ""), data.get("path"), session, schema=False)
    source, _ = catalog.resolve(data.get("source", ""), data.get("path"))
    if s3.remote(source):
        code, variable, context = cloud_loader(source, file)
    elif "retrieval" in file:
        code, variable, context = loader(file["retrieval"], file["absolute"])
    else:
        code, variable, context = file_loader(Path(file["absolute"]))
    cell = get_nb(target).add_cell(source=code, audit_context=context)
    return jsonify(id=cell["id"], variable=variable, notebook=target)
