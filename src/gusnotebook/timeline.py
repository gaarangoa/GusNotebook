"""Read-only timeline over saved records. No file discovery through event payloads."""

from collections import Counter
import difflib
import hashlib
import json
import math
import re
from pathlib import Path

from . import cellhistory, gspy
from .agent_sessions import timestamp
from .document_formats import notebook_format
from .git_process import GitError
from .history import History
from .project_files import read_file, ProjectError
from .project_layout import paths as layout_paths

MAX_EVENTS = 500
MAX_NOTEBOOKS = 80
MAX_CONVERSATIONS = 24
MAX_TEXT = 12000
MAX_REVISION = 48000
MAX_HTML = 256000


def text(value, limit=MAX_TEXT):
    if isinstance(value, list):
        value = "".join(s for s in value if isinstance(s, str))
    return value[:limit] if isinstance(value, str) else ""


def identity(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True).encode()).hexdigest()[:32]


def instant(value):
    try:
        result = timestamp(value)
        return result if math.isfinite(result) and 0 < result < 253402300800 else None
    except (ValueError, OverflowError, AttributeError, TypeError):
        return None


def revision(value, limit):
    if isinstance(value, dict):
        value = value.get("source")
    return text(value, limit + 1)


class Timeline:
    """Build a bounded view for one workspace, folder or document."""

    def __init__(self, runtime, session, query):
        self.runtime = runtime
        self.active_session = session
        self.mode = query.get("mode", "folder")
        if self.mode not in {"folder", "session", "document"}:
            raise ValueError("Choose Folder, Session or Document.")
        self.sessions = {s.id: s for s in runtime.store.all()}
        self.sid = query.get("session") or session.id
        if self.sid not in self.sessions:
            raise ValueError("This workspace session is no longer available.")
        self.folder = Path(query.get("folder") or session.root).expanduser().resolve()
        self.document = query.get("document", "")
        self.events = {}
        self.warnings = set()
        self.recordings = runtime.history.timeline_records()
        self.files = set(runtime.notebooks.paths()) | set(runtime.texts.paths())
        self.folders = {str(self.folder)}
        if self.folder.parent != self.folder:
            self.folders.add(str(self.folder.parent))
        for workspace in self.sessions.values():
            self.files.update(workspace.tabs)
            self.folders.add(workspace.root)
        for group in self.recordings:
            self.files.update(group["documents"])
            if group.get("folder"):
                self.folders.add(group["folder"])
        manager = runtime.projects
        with manager.guard:
            self.projects = [dict(p, events=list(p["events"])) for p in manager.projects.values()]
            if manager.registry_error:
                self.warnings.add("The project registry is unavailable.")
        self.roots = {Path(p["path"]) for p in self.projects}
        for project in self.projects:
            self.files.add(str(Path(project["path"]) / layout_paths(project)["reports"] / "deck.html"))
        self.folders.update(map(str, self.roots))
        self.folders.update(str(Path(path).parent) for path in self.files)
        self.owner = self._owner(self.folder)
        self.turns = {}

    def _owner(self, folder):
        return next((p for p in (folder, *folder.parents) if p in self.roots), None)

    def _inside(self, folder):
        path = Path(folder)
        return path.is_relative_to(self.folder) and (not self.owner or self._owner(path) == self.owner)

    def _visible(self, folder, session, document):
        if self.mode == "session":
            return session == self.sid
        if self.mode == "document":
            return bool(document) and document == self.document
        return self._inside(folder)

    def add(self, key, kind, at, actor, title, origin, *, folder="", session="", document="",
            body="", request_id="", before=None, after=None, **fields):
        folder = str(Path(document).parent) if document else str(folder)
        if not self._visible(folder, session, document):
            return
        group = identity("request", session, request_id) if request_id else ""
        # A prompt can appear on several cells and in the workspace recording.
        event_id = group if kind == "request" and group else identity(*key)
        if event_id in self.events:
            event = self.events[event_id]
            if fields.get("recording"):
                event["recording"] = fields["recording"]
            if len(body) > len(event["body"]):
                event["body"] = text(body)
            if origin not in event["origins"]:
                event["origins"].append(origin)
            return
        event = dict(id=event_id, kind=kind, at=instant(at), actor=text(actor, 80) or "Unknown",
                     title=text(title, 180), origins=[origin], folder=folder, session=session,
                     document=document, body=text(body), group=group, **fields)
        if before is not None or after is not None:
            limit = MAX_HTML if document.lower().endswith((".htm", ".html")) else MAX_REVISION
            old, new = revision(before, limit), revision(after, limit)
            event.update(before=old[:limit], after=new[:limit],
                         shortened=max(len(old), len(new)) > limit)
        self.events[event_id] = event

    def request(self, record, key, at, body, origin, **location):
        sid = text(record.get("session"), 256)
        rid = text(record.get("request_id"), 256)
        provider, conversation = text(record.get("provider")), text(record.get("conversation"))
        if rid and provider and conversation and body and origin in {"Change history", "Project log"}:
            self.turns.setdefault((provider, conversation), {})[rid] = (sid, body.strip())
        self.add(key, "request", at, "You", " ".join(body.split())[:100] or "Agent request", origin,
                 session=sid, request_id=rid, body=body, **location)

    def _covered_by_cells(self, path, doc, group):
        """Fold a full-notebook comparison into matching, already visible cell revisions."""
        try:
            old, new = (json.loads(doc[k])["cells"] for k in ("before", "after"))
            if [c["id"] for c in old] != [c["id"] for c in new]:
                return False
            changed = {(a["id"], text(a["source"], MAX_REVISION + 1), text(b["source"], MAX_REVISION + 1))
                       for a, b in zip(old, new) if a["source"] != b["source"]}
        except (ValueError, TypeError, KeyError, RecursionError):
            return False
        seen = {}
        for event in self.events.values():
            if (event["document"] == path and event["kind"] in {"edit", "external_edit", "undo", "restore"}
                    and event["at"] and group["created"] <= event["at"]
                    and (group["active"] or event["at"] <= group.get("observed", math.inf))):
                key = (event.get("cell"), event.get("before"), event.get("after"))
                if key in changed:
                    seen[key] = event
        if not changed or seen.keys() != changed:
            return False
        for event in seen.values():
            if "Change history" not in event["origins"]:
                event["origins"].append("Change history")
            event.setdefault("recording", group["id"])
        return True

    def _recordings(self):
        for group in self.recordings:
            sid, gid = group["session"], group["id"]
            if self.mode == "session" and sid != self.sid:
                continue
            manual = group["terminal"] == "manual"
            folder = group.get("folder") or next((str(Path(p).parent) for p in group["documents"]), "")
            if manual:
                self.add(("record", gid), "recording", group["created"], "You", group["prompt"],
                         "Change history", folder=folder, session=sid, recording=gid)
            else:
                self.request(group, ("prompt", gid), group["created"], group["prompt"],
                             "Change history", folder=folder, recording=gid)
            for path, doc in group["documents"].items():
                if not self._visible(Path(path).parent, sid, path):
                    continue
                if group["active"]:
                    # Inspect the current version without modifying the stored undo checkpoint.
                    try:
                        doc["after"] = History._read(Path(path))
                    except (OSError, ValueError):
                        self.warnings.add("Some open documents could not be compared.")
                        continue
                if doc["before"] == doc["after"]:
                    continue
                try:
                    old, new = (History._diff_text(path, doc[k]) for k in ("before", "after"))
                except (AttributeError, RecursionError):
                    self.warnings.add("Some notebook revisions could not be compared.")
                    continue
                if notebook_format(path) and (old == new or
                        (not group["undone"] and self._covered_by_cells(path, doc, group))):
                    continue
                # A recording measures an interval. It cannot identify the writer.
                observed = group.get("observed")
                if group["active"]:
                    try:
                        observed = Path(path).stat().st_mtime
                    except OSError:
                        observed = None
                self.add(("diff", gid, path), "comparison", observed,
                         "Observed", "Changes to " + Path(path).name, "Change history",
                         document=path, session=sid, before=old, after=new,
                         body=("Active recording. Compared with the file on disk now." if group["active"]
                               else "Comparison over a recording interval. The author is unknown."),
                         recording=gid)
                if group.get("restored_at"):
                    self.add(("restore", gid, path), "restore", group["restored_at"], "You",
                             "Restored " + Path(path).name, "Change history", document=path,
                             session=sid, before=new, after=old, recording=gid)

    def _notebook(self, path, data):
        cells = data.get("cells", [])
        numbers = {cell.get("id"): i for i, cell in enumerate(cells, 1)}
        if notebook_format(path) == "gspy":
            meta = data["metadata"][gspy.KEY]
            revisions = meta["revisions"]
            if len(meta["journal"]) > MAX_EVENTS:
                self.warnings.add("Only recent journal entries are shown.")
            entries = ((event.get("cell_id"), event) for event in meta["journal"][-MAX_EVENTS:])
            origin = "Document journal"
        else:
            meta = {}
            revisions = {}
            entries = ((cell.get("id"), event) for cell in cells for event in cellhistory.entries(cell))
            origin = "Cell history"
        copied = {}
        for cid, e in entries:
            kind = text(e.get("kind"), 70)
            key = (path, cid, e["id"])
            target = dict(document=path, cell=text(cid, 128), number=numbers.get(cid))
            if kind in ("request", "legacy_request"):
                self.request(e, key, e.get("at"), text(e.get("prompt")), origin, **target)
                continue
            actor = text(e.get("actor"))
            actor = {"User": "You", "External file edit": "Unknown", "Observed in saved HTML": "Observed"}.get(actor, actor)
            title = text(e.get("summary")) or gspy.LABELS.get(kind, kind.replace("_", " ").capitalize())
            before = revisions.get(e.get("before_revision"), e.get("before"))
            after = revisions.get(e.get("after_revision"), e.get("after"))
            if kind in ("run", "run_started"):
                before = None
                after = revisions.get(e.get("executed_revision"), e.get("source"))
            output = e.get("output") or {}
            body = text(e.get("note")) or text(e.get("error"))
            if output:
                errors = ", ".join(map(str, output.get("errors", [])))
                body = f'{output.get("count", 0)} outputs · {errors or "Completed"}' + (f"\n{body}" if body else "")
            destination = text(e.get("destination")) if kind == "export" else ""
            if destination:
                body = destination
            if kind == "run" and e.get("outputs_ref"):
                outputs = meta.get("artifacts", {}).get(e["outputs_ref"], [])
                lines = [text(out.get("text") or out.get("data", {}).get("text/plain"))
                         for out in outputs if isinstance(out, dict)]
                body = "\n".join(filter(None, [body, *lines]))
            sources = e.get("mcp_sources") or []
            if isinstance(e.get("retrieval"), dict):
                sources = [e["retrieval"]]
            refs = [text(x.get("id"), 64) for x in sources if isinstance(x, dict)] if isinstance(sources, list) else []
            if kind == "copy":
                copied[text(e.get("snapshot_id"))] = refs
            elif kind == "export":
                refs = copied.get(text(e.get("snapshot_id")), [])
            self.add(key, kind, e.get("at"), actor, title, origin, **target, body=body, retrievals=refs,
                     session=text(e.get("session"), 256), request_id=text(e.get("request_id"), 256),
                     before=before, after=after, snapshot=text(e.get("snapshot_id"), 256),
                     run=text(e.get("run_id") or e.get("producing_run_id"), 256),
                     destination=destination, status=text(e.get("status"), 70))

    def _notebooks(self):
        candidates = [p for p in self.files if notebook_format(p) and
                      (self.mode == "session" or self._visible(Path(p).parent, "", p))]
        if len(candidates) > MAX_NOTEBOOKS:
            self.warnings.add("Only the first 80 known notebooks were inspected.")
        for path in sorted(candidates)[:MAX_NOTEBOOKS]:
            source = Path(path)
            try:
                # Opening through the registry can migrate or reconcile a notebook on disk.
                if not source.is_file() or source.is_symlink():
                    continue
                if source.stat().st_size > 32 * 1024 * 1024:
                    self.warnings.add("Notebooks over 32 MB were skipped.")
                    continue
                self._notebook(path, json.loads(read_file(source, 32 * 1024 * 1024)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ProjectError):
                self.warnings.add("Some notebook history could not be read.")


    def _project_version(self, project, value):
        if not isinstance(value, dict):
            return value
        digest = text(value.get("artifact_sha256"))
        if not re.fullmatch("[0-9a-f]{64}", digest):
            return None
        try:
            path = self.runtime.projects.directory / project["id"] / "artifacts" / digest
            raw = read_file(path, MAX_HTML)
            if hashlib.sha256(raw).hexdigest() == digest:
                return raw.decode()
        except (OSError, ValueError, ProjectError):
            pass
        self.warnings.add("Some project revisions are unavailable or too large to preview.")
        return None

    def _projects(self):
        for project in self.projects:
            root = Path(project["path"])
            for e in project["events"]:
                key = ("project", project["id"], e["event_id"])
                kind, at = e["kind"], e["time"]
                body = text(e.get("text"))
                if kind == "user_message":
                    self.request(e, key, at, body, "Project log", folder=e.get("folder") or root)
                    continue
                document = ""
                if kind in {"run_accepted", "run_published", "report_edited"}:
                    document = str(root / layout_paths(project)["reports"] / "deck.html")
                elif kind == "analysis_edited":
                    document = str(root / "code/src/project_analysis" / (e["analysis_id"] + ".py"))
                    self.files.add(document)
                title = kind.replace("_", " ").capitalize()
                if e.get("analysis_id"):
                    title += " · " + e["analysis_id"]
                actor = "Agent" if kind == "assistant_message" else "Project"
                if not self._visible(Path(document).parent if document else root, e.get("session"), document):
                    continue
                self.add(key, kind, at, actor, title, "Project log", folder=root, document=document,
                         project=project["id"],
                         session=text(e.get("session")), request_id=text(e.get("request_id")),
                         body=body or text(e.get("error")), run=text(e.get("run_id")),
                         before=self._project_version(project, e.get("report_before", e.get("before"))),
                         after=self._project_version(project, e.get("report_after", e.get("after"))))

    def _conversation(self, row, messages):
        provider, native = row["provider"], row["id"]
        known = self.turns.get((provider, native), {})
        # Native message IDs are not available from every provider. Only merge
        # a single complete prompt with a unique exact match in this conversation.
        users = Counter(m["text"].strip() for m in messages if m["role"] == "user")
        sid = rid = ""
        seen = Counter()
        for msg in messages:
            body = msg["text"]
            stamp = msg.get("at")
            token = identity(provider, native, msg["role"], stamp, body)
            seen[token] += 1
            key = ("message", token, seen[token])
            user = msg["role"] == "user"
            if user:
                candidates = [(s, r) for r, (s, prompt) in known.items() if prompt == body.strip()]
                if len(candidates) == 1 and users[body.strip()] == 1 and not msg.get("truncated"):
                    sid, rid = candidates[0]
                else:
                    sid, rid = "", identity(*key)
            self.add(key, "request" if user else "reply", stamp, "You" if user else provider.title(),
                     " ".join(body.split())[:100], provider.title() + " conversation",
                     folder=row["cwd"], session=sid, request_id=rid, body=body,
                     conversation=row["title"], shortened=bool(msg.get("truncated")))

    def _conversations(self):
        if self.mode == "document" or (self.mode == "session" and not self.turns):
            return
        base = self.folder if self.mode == "folder" else Path("/")
        if not base.is_dir():
            return
        try:
            manager = self.runtime.agent_sessions
            catalog = manager.catalog(str(base), children=True)
            rows = [r for r in catalog["sessions"] if
                    (self.mode == "folder" and self._inside(r["cwd"])) or
                    (self.mode == "session" and any(sid == self.sid for sid, _ in
                     self.turns.get((r["provider"], r["id"]), {}).values()))]
            if catalog["truncated"] or len(rows) > MAX_CONVERSATIONS:
                self.warnings.add("Only recent conversations are shown.")
            for row in rows[:MAX_CONVERSATIONS]:
                self.folders.add(row["cwd"])
                try:
                    preview = manager.preview(row)
                    if preview["truncated"]:
                        self.warnings.add("Some conversations have only a recent excerpt.")
                    self._conversation(row, preview["messages"])
                except (OSError, ValueError):
                    self.warnings.add("Some conversations could not be read.")
        except (OSError, ValueError):
            self.warnings.add("Agent history is unavailable.")

    def _commits(self):
        if self.mode == "session" or (self.mode == "document" and not self.document):
            return
        path = Path(self.document) if self.mode == "document" else self.folder
        cwd = path.parent if self.mode == "document" else path
        if not cwd.is_dir():
            return
        try:
            # Path-limited log only. Do not refresh the index, fetch, or invoke diffs.
            result = self.runtime.git.git(str(cwd), "--no-optional-locks", "--literal-pathspecs", "log", "-40",
                                          "--no-show-signature", "--format=%H%x09%ct%x09%s",
                                          "--", path.name if self.mode == "document" else ".",
                                          check=False, timeout=3)
            if result.returncode:
                return
            for line in result.stdout.splitlines():
                parts = line.split("\t", 2)
                if len(parts) != 3 or not parts[1].isdigit():
                    continue
                sha, seconds, subject = parts
                self.add(("git", sha), "commit", int(seconds), "Git", subject, "Git log",
                         folder=cwd, document=self.document if self.mode == "document" else "",
                         body=sha)
        except (OSError, GitError):
            self.warnings.add("Git history is unavailable.")

    def _connectors(self):
        if self.mode == "document":
            return
        session = self.active_session
        for event in self.runtime.connectors.history.recent(session):
            details = {k: event[k] for k in ("endpoint", "tool", "arguments", "dataset", "version", "sha256")
                       if k in event}
            label = f'{event["connector"]} · {event["tool"]}'
            if event["status"] != "completed":
                label += " · " + event["status"]
            self.add(("mcp", event["id"]), "mcp", event["at"], "MCP", label,
                     f'Connector · {event["agent"].capitalize()}', folder=event["folder"], session=session.id,
                     body=json.dumps(details, indent=2, ensure_ascii=False),
                     retrievals=[event["id"]], saved=event["saved"], connector=event["connector"],
                     status=event["status"])

    def read(self):
        self._projects()
        if self.mode == "document" and self.document and self.document not in self.files:
            raise ValueError("Choose a known workspace document.")
        self._connectors()
        self._notebooks()
        self._recordings()
        self._conversations()
        self._commits()
        # Retain stable source order for ties, including messages without dates.
        events = sorted(self.events.values(), key=lambda e: e["at"] or 0)
        if len(events) > MAX_EVENTS:
            self.warnings.add("Showing the latest 500 events. Choose a narrower view for more detail.")
            events = events[-MAX_EVENTS:]
        budget = 4 * 1024 * 1024
        for event in reversed(events):
            for field in ("body", "before", "after"):
                value = event.get(field, "")
                if len(value) > budget:
                    event[field] = value[:budget]
                    event["shortened"] = True
                budget = max(0, budget - len(value))
            old, new = event.get("before"), event.get("after")
            if (old and new and old != new and not event["shortened"] and
                    max(old.count("\n"), new.count("\n")) < 1500 and budget > 0):
                diff = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
                if diff and len(diff) <= min(MAX_REVISION, budget):
                    event["diff"] = diff
                    budget -= len(diff)
        return dict(events=events, folders=sorted(self.folders), documents=sorted(self.files),
                    sessions=[dict(id=s.id, name=s.name) for s in self.sessions.values()],
                    folder=str(self.folder), warnings=sorted(self.warnings))
