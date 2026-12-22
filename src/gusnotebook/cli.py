"""`gusnb` — write code into the running notebook: same kernel, same document.

This is how an agent puts code in the notebook: `add` appends a cell, runs it on
the live kernel, and prints the output. The cell and its result appear in the
browser immediately.

    gusnb list
    gusnb add "df.head()"                  # add code cell + run it
    gusnb add --md "## Findings"           # add markdown cell
    gusnb add --no-run "import pandas"     # add without running
    gusnb run <cell_id>                    # re-run a cell
    gusnb run-all
    gusnb export-output <cell_id> --file figure.html  # embed this output in a report
    gusnb set <cell_id> "new source"       # replace a cell's source
    gusnb here                             # current cell or visual selection
    gusnb here - --run                     # replace a cell and run it
    gusnb undo <cell_id>                   # put back what a replace overwrote
    gusnb delete <cell_id>
    gusnb clear
    gusnb restart
    gusnb tunnel status                   # hosted tunnel connection state
    gusnb tunnel renew                    # renew transport; keep kernels running

The browser can have several notebooks open in tabs, each with its own kernel.
Commands act on the first open notebook unless you name one with -n:

    gusnb tabs                             # what's open, and on which python
    gusnb -n analysis.ipynb list           # target one tab
    gusnb -n analysis.ipynb add "df.head()"
    gusnb open analysis.ipynb              # open a tab (creates the file)
    gusnb env list                         # saved Python environments
    gusnb env create --package pandas      # next version for this session
    gusnb env info analysis --filter numpy # check installed packages on demand
    gusnb env use analysis                 # bind a saved environment by name
    gusnb env                              # this notebook's interpreter
    gusnb env .venv312                     # switch it, restarting the kernel

Reads code from stdin when the source argument is "-", which avoids quoting
pain for multi-line code:

    gusnb add - <<'PY'
    import pandas as pd
    df = pd.DataFrame({"a": [1, 2]})
    df
    PY

Talks to the app over HTTP, so it works from any directory — including one that
isn't the notebook's. `$NB_URL` (or `$PORT`) points it at a non-default port;
GusNotebook sets `NB_URL` in every terminal it opens.
"""

import argparse
from contextlib import redirect_stdout
import io
import json
import os
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PORT = os.environ.get("PORT", "8888")
BASE = os.environ.get("NB_URL", f"http://127.0.0.1:{PORT}")
SESSION = os.environ.get("NB_SESSION", "")

# Which notebook tab commands act on. Set from -n / $NB_NOTEBOOK; empty means
# "whatever the app has open", which is what a single-notebook session wants.
TARGET = os.environ.get("NB_NOTEBOOK", "")

PREVIEW_CHARS = 512
TOOL_CHARS = 8192


def agent_cli():
    # Pi also sets its provider configuration on already open terminals.
    return bool(os.environ.get("GUSNB_AGENT") or os.environ.get("GUSNB_PI_CONFIG"))


def target_path(value):
    """Absolute path for a -n argument, resolved against the current directory."""
    return str(pathlib.Path(value).expanduser().resolve())


def auth_token():
    token = os.environ.get("NB_TOKEN")
    if token:
        return token
    from . import paths
    parsed = urllib.parse.urlsplit(BASE)
    try:
        connection = paths.state(f"server-{parsed.port or 80}.json")
        info = json.loads(connection.read_text())
        if info.get("url", "").rstrip("/") == BASE.rstrip("/"):
            return info.get("token", "")
    except (OSError, ValueError):
        pass
    return ""


def call(path, method="GET", body=None, timeout=600):
    if TARGET:
        sep = "&" if "?" in path else "?"
        path += sep + urllib.parse.urlencode({"notebook": TARGET})
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json",
               "Authorization": "Bearer " + auth_token()}
    if os.environ.get("NB_TERMINAL"):
        headers["X-Terminal-Id"] = os.environ["NB_TERMINAL"]
        headers["X-Terminal-Cwd"] = urllib.parse.quote(str(pathlib.Path.cwd()), safe="")
    if SESSION:
        headers["X-Session-Id"] = SESSION
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        # The app answered — surface its message, not "is it running?".
        # (HTTPError is a URLError subclass, so it has to be caught first.)
        try:
            body = json.loads(e.read().decode())
        except Exception:
            body = {}
        sys.exit(body.get("error") or f"HTTP {e.code} from {path}")
    except urllib.error.URLError as e:
        sys.exit(f"cannot reach the app at {BASE} — is it running? ({e})")


# --- output formatting ---

RED, DIM, BOLD, RESET = "\033[31m", "\033[2m", "\033[1m", "\033[0m"


def strip_ansi(s):
    import re
    return re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", s)


def show_outputs(outputs, indent="  "):
    if not outputs:
        print(f"{indent}{DIM}(no output){RESET}")
        return
    for o in outputs:
        t = o.get("output_type")
        if t == "stream":
            color = RED if o.get("name") == "stderr" else ""
            for line in o.get("text", "").rstrip("\n").split("\n"):
                print(f"{indent}{color}{line}{RESET}" if color else f"{indent}{line}")
        elif t == "error":
            tb = "\n".join(o.get("traceback") or [])
            text = strip_ansi(tb) if tb else f"{o.get('ename')}: {o.get('evalue')}"
            for line in text.rstrip("\n").split("\n"):
                print(f"{indent}{RED}{line}{RESET}")
        elif t in ("execute_result", "display_data"):
            d = o.get("data", {})
            if "text/plain" in d:
                for line in d["text/plain"].rstrip("\n").split("\n"):
                    print(f"{indent}{line}")
            for mime in d:
                if mime.startswith("image/"):
                    print(f"{indent}{DIM}[{mime} — rendered in the notebook pane]{RESET}")


def show_cell(c, index=None):
    kind = c.get("cell_type", "code")
    count = c.get("execution_count")
    label = f"[{count if count is not None else ' '}]" if kind == "code" else f"[{kind}]"
    prefix = f"{index}. " if index is not None else ""
    print(f"{BOLD}{prefix}{label}{RESET} {DIM}{c['id']}{RESET}")
    # Why this cell looks the way it does, when something wrote it rather than the
    # user. Worth showing before the source: on a re-read mid-loop it says whether
    # this is already your own handiwork.
    if c.get("claude_prompt"):
        print(f"    {DIM}✳ asked: {c['claude_prompt']}{RESET}")
    if c.get("prompt"):
        print(f"    {DIM}AI prompt: {c['prompt']}{RESET}")
    src = (c.get("source") or "").rstrip("\n")
    for line in (src.split("\n") if src else [f"{DIM}(empty){RESET}"]):
        print(f"    {line}")
    if kind == "code" and c.get("outputs"):
        show_outputs(c["outputs"], indent="    ")
    print()


def read_source(value):
    if value == "-":
        if sys.stdin.isatty():
            sys.exit(
                "`gusnb here -` reads a replacement from stdin until EOF. "
                "Pipe it in or use a heredoc; interactive stdin is refused so "
                "the command cannot hang.")
        return sys.stdin.read()
    return value


# --- commands ---

def cmd_list(args):
    data = call("/api/notebook")
    print(f"{DIM}{data['path']} · kernel {data.get('kernel_status')}"
          f" · {data.get('kernel_python')}{RESET}\n")
    for i, c in enumerate(data["cells"]):
        show_cell(c, i)


def cmd_add(args):
    cell_type = "markdown" if args.md else ("raw" if args.raw else "code")
    source = read_source(args.source) if args.source else ""
    body = {"cell_type": cell_type, "source": source}
    if args.after:
        body["after"] = args.after
    if args.index is not None:
        body["index"] = args.index
    cell = call("/api/cells", "POST", body)
    print(f"added {cell['cell_type']} cell {cell['id']}")

    if cell_type == "code" and source.strip() and not args.no_run:
        result = call(f"/api/cells/{cell['id']}/run", "POST", {})
        show_outputs(result.get("outputs"))


def cmd_run(args):
    body = {}
    if args.source:
        body["source"] = read_source(args.source)
    result = call(f"/api/cells/{args.cell_id}/run", "POST", body)
    if "error" in result:
        sys.exit(result["error"])
    show_outputs(result.get("outputs"))


def cmd_run_all(args):
    result = call("/api/run-all", "POST", {})
    print(f"ran {result.get('ran', 0)} cell(s)\n")
    for r in result.get("results", []):
        print(f"{BOLD}{r['cell_id']}{RESET}")
        show_outputs(r.get("outputs"), indent="    ")


def cmd_export_output(args):
    from .output_export import render, snapshot
    document = call("/api/notebook")
    if pathlib.Path(document["path"]).suffix != ".ipynb":
        sys.exit("Export-output currently uses a linked .ipynb notebook.")
    cell = next((cell for cell in document["cells"] if cell["id"] == args.cell_id), None)
    if cell is None:
        sys.exit("No such cell in this notebook.")
    # Pin the resolved notebook even when -n was omitted; browser focus can move.
    endpoint = ("/api/cells/" + urllib.parse.quote(args.cell_id, safe="") + "/history?" +
                urllib.parse.urlencode({"notebook": document["path"]}))
    history = call(endpoint)["events"]
    try:
        payload = snapshot(document["path"], cell, history, args.output)
        exported = render(payload)
        if args.file:
            path = pathlib.Path(args.file).expanduser().resolve()
            if path.suffix.lower() not in {".html", ".htm"}:
                sys.exit("Use an .html file for the exported figure.")
            path.write_text(exported, encoding="utf-8")
        else:
            sys.stdout.write(exported + "\n")
        call(endpoint, "POST", {"kind": "copy", "snapshot_id": payload["snapshot_id"],
                               "output_mime": payload["output_mime"], "source": payload["code"],
                               "note": "Executed output exported for embedding in HTML"})
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
    if args.file:
        print(f"Exported {args.cell_id} to {path}. Insert this HTML fragment into the report; keep its provenance attributes.")


def cmd_set(args):
    # undoable: this replaces source the user may have written by hand, so the
    # old version goes on the cell's undo stack and the ↶ appears in the browser.
    change = {"source": read_source(args.source), "undoable": True}
    if args.code:
        change["cell_type"] = "code"
    cell = call(f"/api/cells/{args.cell_id}", "PATCH", change)
    if "error" in cell:
        sys.exit(cell["error"])
    print(f"updated {args.cell_id}")
    if args.run and cell.get("cell_type") == "code":
        show_outputs(call(f"/api/cells/{args.cell_id}/run", "POST", {}).get("outputs"))


def cmd_prompt_context(args):
    """Report the provider's hook payload and print this turn's skills."""
    payload = json.load(sys.stdin)
    if args.finished:
        # Only the public answer belongs in Chat. Leave other hook data with the provider.
        answer = payload.get("last_assistant_message")
        payload = {"finished": True, "turn_id": payload.get("turn_id"),
                   "answer": answer[:12001] if isinstance(answer, str) else None}
    response = call("/api/prompt", "POST", payload, timeout=2)
    context = response.get("skill_context", "")
    # Old servers may still return entire skill libraries to a newer CLI.
    if len(context) > 4096:
        context = "Use the selected skills in the GusNotebook Skills panel when relevant.\n"
    # Keep input restrictions independent of the skill size guard.
    sys.stdout.write(response.get("data_context", "") + response.get("layout_context", "")
                     + response.get("environment_context", "") + context)


def cmd_skill(args):
    query = urllib.parse.urlencode(dict(id=args.id or '', offset=args.offset))
    page = call('/api/agent-skills?' + query)
    print(page['text'] if args.id else ', '.join(page['skills']))
    if page['next_offset'] is not None:
        print(f"More available with --offset {page['next_offset']}")


def cmd_data(args):
    if args.action == "output":
        if not args.kind and not args.filename:
            print(json.dumps(call("/api/data/output"), ensure_ascii=False, indent=2))
        elif not args.filename:
            raise SystemExit("Specify the output category and a relative filename.")
        else:
            result = call("/api/data/output", "POST",
                          dict(kind=args.kind, filename=args.filename, source=args.source))
            print(result["path"])
        return
    if args.action == "allowed":
        page = call("/api/data/allowed?" + urllib.parse.urlencode(dict(offset=args.offset)))
        for row in page["inputs"]:
            print("folder" if row["folder"] else "file", json.dumps(row["path"], ensure_ascii=False))
        if page["next_offset"] is not None:
            print("More paths. Use --offset", page["next_offset"])
        if not page["inputs"] and not args.offset:
            print("No document data restriction.")
        return
    if args.action == "insert":
        cell = call("/api/data/insert", "POST", dict(path=args.path))
        print("Added", cell["id"], "· Run this cell to load", cell["variable"])
        return
    if args.action == "sources":
        for item in call("/api/data/sources")["sources"]:
            mode = "default" if item["default"] else "writable" if item["writable"] else "read-only"
            print(item["name"], mode, item["path"], sep="\t")
        return
    if args.action == "download":
        if not args.uri.startswith("s3://"):
            raise SystemExit("Use an s3:// location from the catalog.")
        body = dict(path=args.uri, filename=args.filename)
        print(call("/api/data/transfer", "POST", body)["absolute"])
        return
    if args.action == "save":
        print(call("/api/data/save", "POST", dict(retrieval=args.retrieval, path=args.path))["absolute"])
        return
    if args.action == "register":
        result = call("/api/data/register", "POST", dict(path=args.path, note=args.note))
        print(result["absolute"])
        return
    if args.action == "info":
        result = call("/api/data/info?" + urllib.parse.urlencode(dict(path=args.path)))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    params = dict(path=args.path or "", q=getattr(args, "query", ""), offset=args.offset, limit=50)
    if getattr(args, "cursor", None):
        params["cursor"] = args.cursor
    result = call("/api/data/list?" + urllib.parse.urlencode(params))
    roots = {row["id"]: row["path"] for row in call("/api/data/sources")["sources"]}
    for item in result["items"]:
        root = roots[item["source"]]
        path = root.rstrip("/") + "/" + item["path"] if item["path"] else root
        print(path, "/" if item["folder"] else item["size"], sep="\t")
    if result.get("cursor"):
        import shlex
        print("More results. Use --cursor", shlex.quote(result["cursor"]))
    elif result["more"]:
        print("More results. Use --offset", args.offset + len(result["items"]))
    if result["truncated"] or result["skipped"]:
        print("Partial results. Narrow the folder or check source availability.")


def cmd_connector(args):
    if args.action == "history":
        for e in call("/api/connectors/activity")["events"]:
            print(e["id"], e["connector"], e["tool"], "saved" if e["saved"] else e["status"])
        return
    if args.action == "import":
        key = urllib.parse.quote(args.retrieval, safe="")
        cell = call("/api/connectors/activity/" + key + "/import", "POST", {})
        print("Added", cell["id"], "· Run this cell to load", cell["variable"])
        return
    if args.action == "list":
        for item in call("/api/connectors")["connectors"]:
            status = item["status"] if item["enabled"] else "disabled"
            print(item["name"], status)
        return
    response = call("/api/connectors/propose", "POST", {
        "id": args.request, "name": args.name, "url": args.url,
        "stdio": args.stdio, "bearer": args.bearer,
    })
    print(response["status"])


def cmd_here(args):
    """The cell or visual document range the user is on — read or replace it.

    This is the "work on what I'm looking at" entry point: no id to be told, and
    the id it prints is worth pinning for the rest of a fix-and-rerun loop, since
    the user may click elsewhere while you work.
    """
    if args.brief:
        if args.source is not None or args.run or args.full:
            sys.exit("--brief only previews a target.")
        info = call("/api/here?brief=1", timeout=10)
        if info.get("kind") == "markup":
            label = f"Selection in {info['path']}"
            text = info.get("selected_text") or info.get("selected_html") or ""
        elif info.get("cell"):
            label = f"{info['notebook']} cell {info['cell_id']}"
            text = info["cell"].get("source") or ""
        else:
            return
        print(label[:384], text[:PREVIEW_CHARS] + ('…' if len(text) > PREVIEW_CHARS else ''), sep='\n')
        return
    info = call("/api/here", timeout=10)
    if info.get("kind") == "markup":
        if args.source is not None:
            result = call("/api/markup-selection", "PATCH", {
                "selection_id": info["selection_id"],
                "replacement": read_source(args.source),
            }, timeout=30)
            print(f"replaced visual selection {result['selection_id']} in {result['path']}")
            return

        print(f"{BOLD}Visual selection{RESET} {DIM}{info['path']}{RESET}")
        if info.get("selected_text"):
            print(f"\n{BOLD}Selected text{RESET}\n{info['selected_text']}")
        print(f"\n{BOLD}Selected markup — the only range you may replace{RESET}")
        print(info.get("selected_html") or "(empty)")
        print(f"\n{BOLD}Surrounding document context{RESET}")
        print((info.get("context_before") or "") +
              "\n<<< SELECTED REGION >>>\n" +
              (info.get("selected_html") or "") +
              "\n<<< END SELECTED REGION >>>\n" +
              (info.get("context_after") or ""))
        if args.full:
            print(f"\n{BOLD}Full current document{RESET}\n{info.get('document') or ''}")
        else:
            print("\nTo inspect every byte of the current visual document, run "
                  "`gusnb here --full`.")
        print("Edit the file above directly with your normal file tools. Change "
              "only the selected region, preserve the rest of the document, and "
              "save it on disk; GusNotebook will reload the visual editor.")
        return

    cell = info.get("cell")
    if not cell:
        sys.exit(info.get("note") or "no cell is focused")
    cid = info["cell_id"]

    # Target the notebook the caret is actually in, not TARGET's default. Without
    # this, an unqualified `here - --run` would read the focused cell and then
    # PATCH an id that doesn't exist in whichever notebook the fallback picked.
    global TARGET
    TARGET = info["notebook"]

    if args.source is None and not args.run:
        print(f"{DIM}{info['notebook']} · kernel {info.get('kernel_status')}{RESET}\n")
        show_cell(cell)
        if info.get("error"):
            print(f"{RED}this cell's last run failed — the traceback is above{RESET}")
        return

    if args.source is not None:
        cell = call(f"/api/cells/{cid}", "PATCH",
                    {"source": read_source(args.source), "undoable": True})
        if "error" in cell:
            sys.exit(cell["error"])
        print(f"replaced {cid} {DIM}(↶ Undo replace is now on the cell){RESET}")

    if cell.get("cell_type") == "code":
        show_outputs(call(f"/api/cells/{cid}/run", "POST", {}).get("outputs"))


def cmd_undo(args):
    cell = call(f"/api/cells/{args.cell_id}/undo", "POST", {})
    if "error" in cell:
        sys.exit(cell["error"])
    print(f"restored {args.cell_id}")
    show_cell(cell)


def cmd_delete(args):
    call(f"/api/cells/{args.cell_id}", "DELETE")
    print(f"deleted {args.cell_id}")


def cmd_clear(args):
    call("/api/clear-outputs", "POST", {})
    print("cleared outputs")


def cmd_restart(args):
    print("kernel:", call("/api/kernel/restart", "POST").get("status"))


def cmd_tabs(args):
    """What the browser has open, and which interpreter each notebook runs on.

    Grouped by session, because a notebook in a session you aren't looking at is
    still open with a live kernel — invisible in the browser, but `gusnb` can
    target it and should say it's there.
    """
    data = call("/api/tabs")
    primary = data.get("primary")
    mine = {t["path"] for t in data.get("tabs", [])}
    name = data.get("session_name")
    if name:
        print(f"{DIM}session: {name}{RESET}")

    def show(t):
        mark = "*" if t["path"] == primary else " "
        line = f"{mark} {t['kind']:<9} {t['path']}"
        if t["kind"] == "notebook":
            k = call("/api/kernel?notebook=" + urllib.parse.quote(t["path"]))
            line += f"\n            {DIM}{k.get('status')} · {k.get('python')}{RESET}"
        print(line)

    for t in data.get("tabs", []):
        show(t)
    elsewhere = [t for t in data.get("all_tabs", []) if t["path"] not in mine]
    if elsewhere:
        print(f"\n{DIM}open in other sessions:{RESET}")
        for t in elsewhere:
            show(t)


def cmd_open(args):
    """Open a notebook or text file as a tab in the browser."""
    path = target_path(args.path)
    data = call("/api/open", "POST", {"path": path})
    if "error" in data:
        sys.exit(data["error"])
    kind = data.get("kind", "text")
    extra = f" · {len(data['cells'])} cells" if kind == "notebook" else ""
    print(f"opened {kind}: {data.get('path', path)}{extra}")
    if kind == "notebook":
        print(f"{DIM}target it with: gusnb -n {args.path} add ...{RESET}")


def cmd_close(args):
    data = call("/api/close", "POST", {"path": target_path(args.path)})
    print("closed" if data.get("closed") else "was not open")


def cmd_env(args):
    """Show or set the interpreter this notebook's kernel runs on."""
    if args.python == "create":
        if args.name or args.filter or args.restart:
            raise SystemExit("Use gusnb env create [--python VERSION] [--package PACKAGE]…")
        job = call("/api/environments", "POST", dict(python=args.interpreter, packages=args.package,
                                                      description=args.description))
        while job["status"] in {"creating", "installing", "inspecting"}:
            time.sleep(.5)
            job = call("/api/environments/jobs/" + job["id"])
        if job["status"] != "ready":
            raise SystemExit(job.get("error") or "Environment creation failed.")
        print(f"{job['name']} · {job['environment']['python']}")
        return
    if args.interpreter or args.package or args.description:
        raise SystemExit("Use --python, --package and --description with gusnb env create.")
    if args.python == "list":
        data = call("/api/environments/catalog")
        print("Environments folder:", data["location"] or data["session_root"])
        for row in data["environments"]:
            status = "offline" if not row["available"] else "Python " + (row.get("version") or "?")
            if row.get("ipykernel") is False:
                status += ", no ipykernel"
            print(f"{row['label']}  {status}  {row.get('description', '')}".rstrip())
        return
    if args.python in ("info", "use"):
        if not args.name:
            raise SystemExit("Specify an environment name. See gusnb env list.")
        if args.python == "info":
            data = call("/api/environments/packages?" + urllib.parse.urlencode(dict(name=args.name)))
            print(f"{data['label']} · Python {data['version']} · {data['python']}")
            if data.get("description"):
                print(data["description"])
            packages = [p for p in data["packages"] if args.filter.casefold() in p["name"].casefold()]
            print(f"{len(packages)} matching packages" + ("" if data["ipykernel"] else " · no ipykernel"))
            for package in packages[:40]:
                print(package["name"], package["version"])
            if len(packages) > 40:
                print("Showing the first 40. Narrow with --filter PACKAGE.")
        else:
            data = call("/api/venv", "POST", dict(name=args.name, restart=args.restart))
            print(f"{data['notebook']} · {data['label']} · Python {data['version']} · {data['python']}")
        return
    if args.name or args.filter or args.restart:
        raise SystemExit("Use gusnb env list, env info NAME or env use NAME.")
    if not args.python:
        data = call("/api/venvs")
        print(f"{BOLD}current{RESET} {data['current']}")
        print(f"{DIM}{data['notebook']}{RESET}\n")
        for v in data.get("venvs", []):
            note = v.get("origin") or ""
            if not v.get("ipykernel"):
                note = (note + " · no ipykernel").strip(" ·")
            print(f"  {v['label']:<18} {v.get('version') or '?':<8} "
                  f"{DIM}{note}{RESET}\n    {DIM}{v['python']}{RESET}")
        return

    # Keep a venv's bin/python symlink: resolving it selects the base interpreter
    # and loses the environment's packages. Only expand/absolutize this path.
    python = os.path.abspath(os.path.expanduser(args.python))
    data = call("/api/venv", "POST", {"python": python})
    if "error" in data:
        sys.exit(data["error"])
    print(f"kernel now on Python {data['version']} — {data['python']}")


def cmd_tunnel(args):
    if args.action == "renew":
        result = call("/api/tunnel-host", method="POST", body={}, timeout=10)
        print(f"Renewal requested for {result['name']}. Notebooks, kernels and terminals stay running.")
        print("Use gusnb tunnel status to check progress, then reconnect your local client if needed.")
    else:
        result = call("/api/tunnel-host", timeout=10)
        print(f"{result['name']}: {result['state']}")
        if result.get("error"):
            print(result["error"])


def cmd_project(args):
    from .project_agent import catalog_page, instructions_for, prompt_hint, summary
    # A live terminal can create/open another project without restarting its
    # shell. Its server binding takes precedence over its original environment.
    project = args.project_id or (os.environ.get("NB_PROJECT") if not os.environ.get("NB_TERMINAL") else None)
    if args.action == "list":
        result = call("/api/projects")
    elif args.action == "create":
        result = call("/api/projects", "POST", {"name": args.name, "location": target_path(args.location)})
    elif args.action == "open":
        result = call("/api/projects/" + urllib.parse.quote(args.id, safe="") + "/open", "POST", {})
    else:
        linked = None
        brief = args.action == 'context' and args.brief
        if not project:
            need_details = not brief and args.action in ('context', 'rules', 'sources')
            linked = call("/api/projects/context" + ("" if need_details else "?brief=1"))
            project = linked["id"]
        base = "/api/projects/" + urllib.parse.quote(project, safe="")
        if args.action in {"context", "rules", "sources"}:
            result = linked or call(base)
            if brief:
                sys.stdout.write(prompt_hint(result))
                return
            if args.action == "rules":
                print(instructions_for(result))
                return
            if args.action == 'sources':
                result = project_page(result, 'sources', args)
            else:
                result = summary(result)
        elif args.action == "status":
            result = call(base)
            result = {key: result.get(key) for key in ("id", "name", "job", "environment")}
        elif args.action == "source":
            source = {"path": target_path(args.path or args.path_or_label)}
            if args.path:
                source["id"] = args.path_or_label
            if args.description:
                source['description'] = args.description
            result = call(base + "/sources", "POST", {"sources": [source]})
            saved = [s for s in result['sources'] if s['path'] == source['path']]
            result = catalog_page(saved, 'sources', '', 0, 1)
        elif args.action == 'inputs':
            query = {'offset': args.offset, 'limit': args.limit}
            if args.path:
                query['path'] = args.path
            result = call(base + '/inputs?' + urllib.parse.urlencode(query))
        elif args.action == 'data':
            if args.file:
                raw = sys.stdin.read() if args.file == '-' else pathlib.Path(args.file).read_text()
                result = call(base + '/data', 'POST', json.loads(raw))
                saved = result['processed_data'][-1]
                if 'notebook_history_warning' in result:
                    print(result['notebook_history_warning'], file=sys.stderr)
                result = {'processed_data': [{k: saved[k] for k in ('path', 'producer', 'size')}]}
            else:
                result = project_page(call(base + '/data'), 'processed_data', args)
        elif args.action == "prepare":
            result = call(base + "/prepare", "POST", {})
        elif args.action == "report":
            if args.file:
                if not args.revision:
                    sys.exit("Read the report first and pass its --revision before saving.")
                html = sys.stdin.read() if args.file == "-" else pathlib.Path(args.file).read_text()
                result = call(base + "/report", "POST", {"html": html, "revision": args.revision})
            else:
                result = call(base + "/report")
        elif args.action == "note":
            text = sys.stdin.read() if args.text == "-" else args.text
            result = call(base + "/notes", "POST", {"text": text})
    if args.action in ('create', 'open'):
        result = {**summary(result), 'instructions': prompt_hint(result).strip(),
                  'skill_context': result.get('skill_context', '')[:768]}
    print(json.dumps(result, indent=None if agent_cli() else 2, ensure_ascii=False))


def project_page(project, key, args):
    from .project_agent import catalog_page
    try:
        return catalog_page(project.get(key, []), key, args.query, args.offset, args.limit, args.details)
    except ValueError as exc:
        sys.exit(str(exc))


def main():
    p = argparse.ArgumentParser(
        prog="gusnb",
        description="Drive GusNotebook's notebook pane from the terminal.")
    p.add_argument("-n", "--notebook", metavar="PATH",
                   help="which open notebook to act on (default: the first one)")
    p.add_argument("--output-offset", type=int, default=0,
                   help="start at this character in a long read-only result")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="show all cells and their outputs").set_defaults(fn=cmd_list)

    a = sub.add_parser("add", help="add a cell (code cells run unless --no-run)")
    a.add_argument("source", nargs="?", default="", help='source, or "-" for stdin')
    a.add_argument("--md", "--markdown", action="store_true", dest="md")
    a.add_argument("--raw", action="store_true")
    a.add_argument("--no-run", action="store_true")
    a.add_argument("--after", help="insert after this cell id")
    a.add_argument("--index", type=int, help="insert at this position")
    a.set_defaults(fn=cmd_add)

    r = sub.add_parser("run", help="run one cell")
    r.add_argument("cell_id")
    r.add_argument("source", nargs="?", help='optional new source, or "-" for stdin')
    r.set_defaults(fn=cmd_run)

    sub.add_parser("run-all", help="run every code cell").set_defaults(fn=cmd_run_all)

    e = sub.add_parser("export-output", help="export a cell's executed output as HTML with its code and provenance")
    e.add_argument("cell_id")
    e.add_argument("--file", help="write an HTML fragment to this path (otherwise stdout)")
    e.add_argument("--output", type=int, default=0, help="displayed output index, starting at 0; excludes streams")
    e.set_defaults(fn=cmd_export_output)

    s = sub.add_parser("set", help="replace a cell's source")
    s.add_argument("cell_id")
    s.add_argument("source", help='new source, or "-" for stdin')
    s.add_argument("--code", action="store_true", help="convert the target cell to runnable Python")
    s.add_argument("--run", action="store_true")
    s.set_defaults(fn=cmd_set)

    hook = sub.add_parser(
        "prompt-context", help="read agent hook JSON from stdin and return selected skills"
    )
    hook.add_argument("--finished", action="store_true", help="report the end of the agent turn")
    hook.set_defaults(fn=cmd_prompt_context)

    skill = sub.add_parser("skill", help="list enabled skills or read one by ID")
    skill.add_argument("id", nargs="?")
    skill.add_argument("--offset", type=int, default=0)
    skill.set_defaults(fn=cmd_skill)

    data = sub.add_parser("data", help="browse the data catalog and save connector results",
                          description="Use absolute paths in registered folders or paths relative to the default.")
    data.set_defaults(fn=cmd_data)
    actions = data.add_subparsers(dest="action", required=True)
    output = actions.add_parser("output", help="show session paths or prepare a new file destination")
    output.add_argument("kind", nargs="?", help="notebooks, scripts, tests, raw, processed, models, reports, "
                        "presentations, figures, tables, metrics or standardized")
    output.add_argument("filename", nargs="?", help="relative filename within the chosen category")
    output.add_argument("--source", help="mirror a catalog input folder, required for standardized copies")
    actions.add_parser("sources", help="list sources and the default catalog folder")
    actions.add_parser("allowed", help="show the current document's selected inputs").add_argument("--offset", type=int, default=0)
    actions.add_parser("insert", help="add a data-loading cell without running it").add_argument("path")
    for name in ("list", "search"):
        action = actions.add_parser(name, help="list a folder" if name == "list" else "find names across sources")
        if name == "search":
            action.add_argument("query")
        action.add_argument("path", nargs="?")
        action.add_argument("--offset", type=int, default=0)
        if name == "list":
            action.add_argument("--cursor", help="continue an S3 listing")
    download = actions.add_parser("download", help="copy an S3 object into session raw data")
    download.add_argument("uri", help="registered s3://bucket/path")
    download.add_argument("filename", nargs="?", help="relative output path within session raw data")
    actions.add_parser("info", help="inspect file metadata").add_argument("path")
    registered = actions.add_parser("register", help="record an existing file without copying it")
    registered.add_argument("path")
    registered.add_argument("--note", default="")
    saved = actions.add_parser("save", help="save a connector result in session raw data")
    saved.add_argument("retrieval", help="ID from gusnb connector history")
    saved.add_argument("path", nargs="?", help="relative JSON filename within session raw data")

    connector = sub.add_parser("connector", help="list MCP servers or propose one for chat review")
    connector.set_defaults(fn=cmd_connector)
    actions = connector.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="list registered servers and their status")
    actions.add_parser("history", help="recent tool calls and saved results in this session")
    imported = actions.add_parser("import", help="add a saved result to a notebook without executing it")
    imported.add_argument("retrieval", help="saved retrieval ID from gusnb connector history")
    proposed = actions.add_parser("propose", help="send a proposal to the chat that requested setup")
    proposed.add_argument("request", help="setup ID from the chat")
    proposed.add_argument("name", help="short lowercase name, e.g. research-docs")
    proposed.add_argument("url", nargs="?", help="Streamable HTTP endpoint without credentials")
    proposed.add_argument("--bearer", action="store_true", help="require a bearer token in Connectors or GUSNB_MCP_<NAME>_TOKEN")
    proposed.add_argument("--stdio", nargs=argparse.REMAINDER, help="executable and arguments, without credentials")

    h = sub.add_parser(
        "here", help="the current cell or selected HTML/SVG region: read or replace")
    h.add_argument("source", nargs="?",
                   help='replace the current target with this, or "-" for stdin')
    h.add_argument("--run", action="store_true",
                   help="run a notebook cell (ignored for visual document selections)")
    h.add_argument("--full", action="store_true",
                   help="include the full current visual document as context")
    h.add_argument("--brief", action="store_true", help="preview the target without outputs")
    h.set_defaults(fn=cmd_here)

    u = sub.add_parser("undo", help="put back the source a replace overwrote")
    u.add_argument("cell_id")
    u.set_defaults(fn=cmd_undo)

    d = sub.add_parser("delete", help="delete a cell")
    d.add_argument("cell_id")
    d.set_defaults(fn=cmd_delete)

    sub.add_parser("clear", help="clear all outputs").set_defaults(fn=cmd_clear)
    sub.add_parser("restart", help="restart the kernel").set_defaults(fn=cmd_restart)

    sub.add_parser("tabs", help="list open tabs and their kernels").set_defaults(fn=cmd_tabs)

    o = sub.add_parser("open", help="open a file as a tab in the browser")
    o.add_argument("path")
    o.set_defaults(fn=cmd_open)

    c = sub.add_parser("close", help="close a tab")
    c.add_argument("path")
    c.set_defaults(fn=cmd_close)

    e = sub.add_parser("env", help="show or set this notebook's Python")
    e.add_argument("python", nargs="?",
                   help="list, create, info, use, a virtualenv directory or a Python binary")
    e.add_argument("name", nargs="?", help="saved environment name for info or use")
    e.add_argument("--filter", default="", help="filter installed package names for info")
    e.add_argument("--restart", action="store_true", help="allow use to replace a live notebook kernel")
    e.add_argument("--python", dest="interpreter", help="Python version or interpreter for create")
    e.add_argument("--package", action="append", default=[], help="requirement for create (repeatable)")
    e.add_argument("--description", default="", help="catalog description for create")
    e.set_defaults(fn=cmd_env)

    t = sub.add_parser("tunnel", help="check or renew this server's hosted tunnel without restarting the workspace")
    t.add_argument("action", nargs="?", choices=["status", "renew"], default="status")
    t.set_defaults(fn=cmd_tunnel)

    project = sub.add_parser("project", help="drive the active report-first project from its terminal")
    project.add_argument("--project-id", help="override NB_PROJECT (normally supplied by the project terminal)")
    commands = project.add_subparsers(dest="action", required=True)
    for name in ("list", "rules", "status", "prepare"):
        commands.add_parser(name).set_defaults(fn=cmd_project)
    context = commands.add_parser("context", help="project paths and catalog counts")
    context.add_argument("--brief", action="store_true", help="only the project name and access reminder")
    context.set_defaults(fn=cmd_project)
    create = commands.add_parser("create", help="create and open a linked report and Jupyter notebook")
    create.add_argument("name")
    create.add_argument("location", help="existing parent folder")
    create.set_defaults(fn=cmd_project)
    opening = commands.add_parser("open", help="open a project in normal document tabs and bind this terminal")
    opening.add_argument("id")
    opening.set_defaults(fn=cmd_project)
    source = commands.add_parser("source", help="reference an approved data file in place; never copy it")
    source.add_argument("path_or_label", metavar="PATH_OR_LABEL", help="original file path, or an optional label followed by its path")
    source.add_argument("path", nargs="?", help="original file path when specifying a label")
    source.add_argument('--description', help='what this raw data contains and its origin')
    source.set_defaults(fn=cmd_project)
    inputs = commands.add_parser('inputs', help='show manually approved data paths, or browse an approved directory')
    inputs.add_argument('path', nargs='?', help='approved path, relative to the project or absolute')
    inputs.add_argument('--offset', type=int, default=0)
    inputs.add_argument('--limit', type=int, default=100)
    inputs.set_defaults(fn=cmd_project)
    data = commands.add_parser('data', help='read the data catalog or record a processed dataset and its producing code')
    data.add_argument('--file', help='processed-data metadata JSON file, or - for stdin; paths are relative to the project')
    data.set_defaults(fn=cmd_project)
    sources = commands.add_parser('sources', help='find registered, approved raw inputs')
    sources.set_defaults(fn=cmd_project)
    for catalog in (sources, data):
        catalog.add_argument('--query', default='', help='filter by name, path or description')
        catalog.add_argument('--details', action='store_true', help='inspect one matching record at a time')
        catalog.add_argument('--offset', type=int, default=0)
        catalog.add_argument('--limit', type=int, default=8)
    report = commands.add_parser("report", help="read or save HTML with an optimistic revision check")
    report.add_argument("--file", help='HTML file, or "-" for stdin')
    report.add_argument("--revision")
    report.set_defaults(fn=cmd_project)
    note = commands.add_parser("note", help="save the agent response/decisions in project history")
    note.add_argument("text", help='message, or "-" for stdin')
    note.set_defaults(fn=cmd_project)

    args = p.parse_args()
    if args.notebook:
        global TARGET
        TARGET = target_path(args.notebook)
    readable = (args.cmd in ('list', 'tabs') or
                (args.cmd == 'data' and args.action in ('sources', 'list', 'search', 'info', 'allowed')) or
                (args.cmd == 'here' and args.source is None and not args.run) or
                (args.cmd == 'project' and args.action in ('list', 'inputs', 'status', 'report', 'data', 'sources')
                 and not getattr(args, 'file', None)))
    if args.output_offset < 0 or (args.output_offset and not readable):
        p.error("Use a nonnegative --output-offset with a read-only command.")
    if not agent_cli() and not args.output_offset:
        return args.fn(args)
    # Bound what the agent sees, never the notebook, exported file or stored
    # results. Keep long JSON tool responses parseable and identify excerpts.
    with redirect_stdout(io.StringIO()) as stream:
        args.fn(args)
    text = stream.getvalue()
    start, end = args.output_offset, args.output_offset + TOOL_CHARS
    if not start and len(text) <= end:
        sys.stdout.write(text)
    elif args.cmd == 'project':
        print(json.dumps(dict(excerpt=text[start:end], total_chars=len(text),
                              next_output_offset=end if readable and end < len(text) else None),
                         ensure_ascii=False))
    else:
        print(text[start:end])
        if readable and end < len(text):
            print(f"[Excerpt. Continue with gusnb --output-offset {end} before the command.]")
        elif end < len(text):
            print("[Output shortened. Inspect the saved result instead of repeating the action.]")


if __name__ == "__main__":
    main()
