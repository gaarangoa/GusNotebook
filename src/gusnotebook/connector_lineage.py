"""Bind an imported MCP receipt to a loader and infer Python dependencies per kernel."""

import ast
from datetime import datetime, timezone
import hashlib
import json
import re
import uuid


def digest(source):
    return hashlib.sha256(source.encode()).hexdigest()


def loader(event, path, *, read_code=None):
    # Only parse JSON after verifying the saved result. Never interpolate returned text as Python.
    if read_code is None:
        read_code = f"from pathlib import Path\n_mcp_bytes = Path({str(path)!r}).read_bytes()"
    variable = "mcp_" + re.sub("[^a-z0-9_]", "_", event["connector"]) + "_" + event["id"][-6:]
    code = f"""# Saved MCP result
import hashlib, json
{read_code}
if hashlib.sha256(_mcp_bytes).hexdigest() != {event["sha256"]!r}:
    raise ValueError("The saved MCP result has changed")
{variable} = json.loads(_mcp_bytes)
del _mcp_bytes"""
    receipt = {k: event[k] for k in ("id", "connector", "endpoint", "tool", "arguments", "sha256",
                                     "dataset", "version", "agent") if k in event}
    receipt["retrieved"] = datetime.fromtimestamp(event["at"], timezone.utc).isoformat()
    return code, variable, dict(actor="MCP", session=event["session"], retrieval=receipt,
                                loader_sha256=digest(code), variable=variable,
                                summary=f'Imported {receipt["connector"]} · {receipt["tool"]}',
                                note=json.dumps(receipt, indent=2, ensure_ascii=False))


def _names(stmt):
    reads, writes = set(), set()
    for node in ast.walk(stmt):
        if isinstance(node, ast.Name):
            (reads if isinstance(node.ctx, ast.Load) else writes).add(node.id)
        elif isinstance(node, ast.alias):
            writes.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            writes.add(node.name)
    if isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
        reads.add(stmt.target.id)
    return reads, writes


def trace(kernel, doc, cell_id, source, outputs, run_id):
    """Only successful executions update bindings. Never treat notebook position
    or the latest tool call as evidence of data use.
    """
    generation = getattr(kernel, "generation", None)
    if generation is None:
        return {}
    if getattr(kernel, "_mcp_generation", None) != generation:
        kernel._mcp_generation = generation
        kernel._mcp_bindings = {}
    bindings = kernel._mcp_bindings
    loader_cell = source.startswith("# Saved MCP result\n")
    if not bindings and not loader_cell:
        return {}
    if any(out.get("output_type") == "error" for out in outputs):
        bindings.clear()  # assignments preceding a Python exception may have succeeded
        return {}
    run_id = run_id or uuid.uuid4().hex
    ref = dict(cell=cell_id, run=run_id, code_sha256=digest(source))
    if loader_cell:
        events = doc.cell_history(cell_id)["events"]
        imported = next((e for e in events if e.get("kind") == "created"
                         and e.get("loader_sha256") == ref["code_sha256"]), None)
        if (imported and isinstance(imported.get("retrieval"), dict)
                and isinstance(imported["retrieval"].get("id"), str)
                and isinstance(imported["retrieval"].get("connector"), str)
                and isinstance(imported["retrieval"].get("tool"), str)
                and isinstance(imported.get("variable"), str)):
            receipt = dict(imported["retrieval"], cells=[ref])
            bindings[imported["variable"]] = {receipt["id"]: receipt}
            return dict(run_id=run_id, mcp_sources=[receipt], note="Verified saved MCP result")
    try:
        statements = ast.parse(source).body
    except (SyntaxError, RecursionError, ValueError):
        bindings.clear()
        return {}
    used = {}
    for stmt in statements:
        reads, writes = _names(stmt)
        incoming = {}
        for name in sorted(reads):
            for key, receipt in bindings.get(name, {}).items():
                previous = incoming.get(key, {}).get("cells", [])
                steps = {s["run"]: s for s in previous + receipt["cells"] if s != ref}
                incoming[key] = dict(receipt, cells=[*steps.values(), ref])
        used.update(incoming)
        for name in writes:
            if incoming and isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                bindings[name] = incoming
            else:
                bindings.pop(name, None)
    if not used:
        return {}
    names = ", ".join(f'{r["connector"]} · {r["tool"]}' for r in used.values())
    return dict(run_id=run_id, mcp_sources=list(used.values()), note="Inferred from Python references to " + names)
