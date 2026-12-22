"""Sessions: named groups of tabs, so several projects don't share one page.

A session records a stable project root, output settings, the last Files location
and which tabs and terminals belong to it. Switching sessions
changes what the browser shows and where the file panel points — it does not
close documents or shut kernels down, so a training run in another session keeps
going and you come back to a live kernel.

That "nothing is torn down" choice is why membership is tracked here rather than
inferred: the server holds every open document at once, so something has to say
which subset is yours right now.

Deleting a session is the one destructive operation — its tabs and kernels are
released, because a session you can no longer see must not leave kernels running
where nothing can reach them.

Not to be confused with `terminals.Session`, which is one PTY. A session here
can own several of those.

State lives in `sessions.json` beside `settings.json`, in the state directory
(see `paths.py`): absolute paths and a per-machine layout, so it belongs to the
user rather than to the installed package.
"""

import json
import os
import pathlib
import threading
import uuid

from werkzeug.local import LocalProxy

from . import paths, session_layout

STORE_PATH = LocalProxy(lambda: paths.state("sessions.json"))


def _slug(name):
    """An id from a name: readable in the JSON, safe as a dict key."""
    keep = [c.lower() if c.isalnum() else "-" for c in name.strip()]
    out = "".join(keep).strip("-")
    while "--" in out:
        out = out.replace("--", "-")
    return out or "session"


class Session:
    def __init__(self, sid, name, root, tabs=None, terminals=None, active=None,
                 instructions="", restrictions=None, enabled_skills=None):
        self.id = sid
        # A deleted session's human-readable slug can be reused. Its grants cannot.
        self.connector_scope = uuid.uuid4().hex
        self.name = name
        self.root = str(root)
        self.browser_path = self.root
        self.layout = session_layout.defaults()
        # Order is the tab order the browser shows, so it's a list, not a set.
        self.tabs = list(tabs or [])
        self.terminals = list(terminals or [])
        self.active = active
        # Private per-document inputs survive closing a tab and stay out of
        # session summaries, notebook metadata and exported reports.
        self.document_data = {}
        # Only the remote user's explicit connector choices, keyed by provider identity.
        self.inherited_connectors = {}
        # Standing instructions for agents in this session only, added to the
        # app-wide ones from Settings. A session is a project, and a project's
        # guardrails don't belong to every other project on the machine.
        self.instructions = instructions or ""
        # Only the selection is local to this workspace. Read the shared
        # markdown again on each agent prompt, including in running terminals.
        self.enabled_skills = list(dict.fromkeys(enabled_skills or []))
        # What Claude may not do here, on top of the app-wide set. Unioned with
        # it rather than replacing it: a session tightens, never loosens.
        self.restrictions = dict(restrictions or {})

    def to_json(self):
        return {"id": self.id, "name": self.name, "root": self.root,
                "browser_path": self.browser_path, **self.layout,
                "tabs": list(self.tabs), "terminals": list(self.terminals),
                "active": self.active, "instructions": self.instructions,
                "enabled_skills": list(self.enabled_skills),
                "restrictions": dict(self.restrictions)}

    @classmethod
    def from_json(cls, d):
        session = cls(d.get("id") or _slug(d.get("name", "")),
                   d.get("name") or "Session",
                   d.get("root") or str(paths.work_dir()),
                   d.get("tabs"), d.get("terminals"), d.get("active"),
                   d.get("instructions") or "",
                   d.get("restrictions") or {}, d.get("enabled_skills"))
        scope = d.get("connector_scope")
        session.browser_path = d.get("browser_path") or session.root
        session.layout.update({k: d[k] for k in session_layout.FIELDS if k in d})
        session.document_data = d.get("document_data", {})
        session.inherited_connectors = d.get("inherited_connectors", {})
        if isinstance(scope, str) and len(scope) == 32 and all(c in "0123456789abcdef" for c in scope):
            session.connector_scope = scope
        return session


class SessionStore:
    """Every session, which one is current, and what belongs to each."""

    def __init__(self, path=STORE_PATH):
        self.path = pathlib.Path(path)
        self._lock = threading.RLock()
        self._sessions = {}
        self._current = None
        self._load()

    # --- persistence ---

    def _load(self):
        data = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        for d in data.get("sessions") or []:
            s = Session.from_json(d)
            self._sessions[s.id] = s
        self._current = data.get("current")
        # Older stores had no library inventory and wrote [] even for sessions
        # that had never touched the picker. After migration, [] means all off.
        self._skill_ids = data.get("skill_ids")
        if self._current not in self._sessions:
            self._current = next(iter(self._sessions), None)

        if any(not s.get("connector_scope") for s in data.get("sessions", [])):
            self._save()

    def _save(self):
        """Write atomically — a half-written file would lose every session."""
        payload = {"current": self._current, "skill_ids": self._skill_ids,
                   "sessions": [dict(s.to_json(), connector_scope=s.connector_scope, document_data=s.document_data,
                                     inherited_connectors=s.inherited_connectors)
                                for s in self._sessions.values()]}
        tmp = str(self.path) + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp, str(self.path))
        except OSError:
            return False
        return True

    # --- the current session ---

    def ensure_default(self, name, root, tabs=()):
        """Guarantee at least one session exists, for a first-ever launch."""
        with self._lock:
            if self._sessions:
                return self.current()
            s = self.create(name, root, switch=True)
            for p in tabs:
                s.tabs.append(str(p))
            self._save()
            return s

    def current(self):
        with self._lock:
            return self._sessions.get(self._current)

    def switch(self, sid):
        with self._lock:
            if sid not in self._sessions:
                raise ValueError(f"no such session: {sid}")
            self._current = sid
            self._save()
            return self._sessions[sid]

    def all(self):
        with self._lock:
            return list(self._sessions.values())

    def get(self, sid):
        with self._lock:
            return self._sessions.get(sid)

    # --- lifecycle ---

    def create(self, name, root, switch=True, *, layout=None, instructions=""):
        # self._lock is an RLock, so this is safe to call from ensure_default,
        # which is already holding it.
        with self._lock:
            name = (name or "").strip() or "Session"
            sid = base = _slug(name)
            # Two sessions may share a name; ids must not. Suffix rather than
            # refuse — the name is the user's label, not a key.
            n = 2
            while sid in self._sessions:
                sid = f"{base}-{n}"
                n += 1
            s = Session(sid, name, root, enabled_skills=self._skill_ids, instructions=instructions)
            if layout:
                session_layout.apply_ignore(root, layout)
                s.layout = layout
            previous = self._current
            self._sessions[sid] = s
            if switch or self._current is None:
                self._current = sid
            if not self._save():
                self._current = previous
                del self._sessions[sid]
                raise OSError("Could not save session settings.")
            return s

    def configure(self, sid, catalog, changes):
        """Save a session edit as one operation, without switching the current view."""
        with self._lock:
            s = self._sessions.get(sid)
            if not s:
                raise ValueError("Unknown session.")
            name = changes.get("name", s.name)
            instructions = changes.get("instructions", s.instructions)
            if not isinstance(name, str) or not name.strip() or not isinstance(instructions, str):
                raise ValueError("Provide a session title and plain text instructions.")
            root, layout = s.root, s.layout
            if changes.keys() & (session_layout.FIELDS | {"root"}):
                root = session_layout.directory(changes.get("root", root))
                layout = session_layout.configure(catalog, root, layout, changes, session_name=name.strip())
                if root != s.root or layout != s.layout or "organization" in changes:
                    session_layout.apply_ignore(root, layout)
            previous = s.name, s.instructions, s.root, s.browser_path, s.layout
            if root != s.root:
                s.browser_path = root
            s.name, s.instructions, s.root, s.layout = name.strip(), instructions.strip(), root, layout
            if not self._save():
                s.name, s.instructions, s.root, s.browser_path, s.layout = previous
                raise OSError("Could not save session settings.")

    def set_browser_path(self, sid, path):
        with self._lock:
            s = self._sessions.get(sid)
            if not s:
                raise ValueError("Unknown session.")
            s.browser_path = str(path)
            self._save()

    def rename(self, sid, name):
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            name = (name or "").strip()
            if not name:
                raise ValueError("a session needs a name")
            s.name = name
            self._save()
            return s

    def set_instructions(self, sid, text):
        """Standing instructions for agents in this session.

        Read when a terminal starts, so this affects the next agent you open,
        not the ones already running — its instructions are fixed at launch.
        """
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            s.instructions = (text or "").strip()
            self._save()
            return s

    def sync_skills(self, ids):
        """Enable new library entries everywhere, preserving each session's choices."""
        with self._lock:
            ids = sorted(set(ids))
            if ids == self._skill_ids:
                return False
            available = set(ids)
            known = set(self._skill_ids or [])
            added = [key for key in ids if key not in known]
            for s in self._sessions.values():
                enabled = [key for key in s.enabled_skills if key in available]
                # Keep explicit selections from the old opt-in version.
                if self._skill_ids is not None or not s.enabled_skills:
                    enabled.extend(key for key in added if key not in enabled)
                s.enabled_skills = enabled
            self._skill_ids = ids
            self._save()
            return True

    def set_skill_enabled(self, sid, skill, enabled):
        """Change one checkbox without overwriting other windows' selections."""
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            previous = s.enabled_skills
            if enabled == (skill in previous):
                return
            if enabled:
                s.enabled_skills = [*previous, skill]
            else:
                s.enabled_skills = [key for key in previous if key != skill]
            if not self._save():
                s.enabled_skills = previous
                raise OSError("Could not save this session's skill preferences")

    def replace_skill(self, old, new=None):
        """Follow a shared skill's rename or deletion in every workspace."""
        with self._lock:
            changed = False
            if self._skill_ids is not None and old in self._skill_ids:
                self._skill_ids = sorted((set(self._skill_ids) - {old}) | ({new} if new else set()))
                changed = True
            for s in self._sessions.values():
                if old in s.enabled_skills:
                    keys = (new if key == old else key for key in s.enabled_skills)
                    s.enabled_skills = list(dict.fromkeys(key for key in keys if key))
                    changed = True
            if changed:
                self._save()
            return changed

    def set_restrictions(self, sid, restrictions):
        """What Claude may not do in this session, on top of the app-wide set.

        Read when a terminal starts, like the instructions, so this binds the
        next Claude you open rather than the ones already running — permission
        rules are fixed at launch along with the rest of the settings file.
        """
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            s.restrictions = dict(restrictions or {})
            self._save()
            return s

    def move_paths(self, old, new):
        def moved(path):
            return new + path[len(old):] if path == old or path.startswith(old + os.sep) else path
        with self._lock:
            for s in self._sessions.values():
                s.root = moved(s.root)
                s.browser_path = moved(s.browser_path)
                s.layout["artifacts"] = moved(s.layout["artifacts"])
            self._save()

    def set_inherited_connector(self, session, key, grant):
        with self._lock:
            if self._sessions.get(session.id) is not session:
                raise OSError("Session no longer exists.")
            previous = session.inherited_connectors
            session.inherited_connectors = dict(previous)
            if grant:
                session.inherited_connectors[key] = grant
            else:
                session.inherited_connectors.pop(key, None)
            if not self._save():
                session.inherited_connectors = previous
                raise OSError("Could not save connector preferences.")

    def set_document_data(self, sid, path, inputs):
        with self._lock:
            s = self._sessions.get(sid)
            if not s or path not in s.tabs:
                raise ValueError("Open this document in the current session first.")
            previous = s.document_data
            s.document_data = dict(previous)
            if inputs:
                s.document_data[path] = inputs
            else:
                s.document_data.pop(path, None)
            if not self._save():
                s.document_data = previous
                raise OSError("Unable to save the document's data selection.")

    def set_active(self, sid, path):
        """Remember the tab visible in one workspace without changing membership."""
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            path = str(path) if path else None
            if path is not None and path not in s.tabs:
                raise ValueError("the active file is not open in this session")
            s.active = path
            self._save()
            return s

    def set_tabs(self, sid, paths):
        """Persist a reordered tab list without adding or removing membership."""
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                raise ValueError(f"no such session: {sid}")
            current = list(s.tabs)
            requested = [str(p) for p in paths]
            ordered = []
            for p in requested:
                if p in current and p not in ordered:
                    ordered.append(p)
            for p in current:
                if p not in ordered:
                    ordered.append(p)
            s.tabs = ordered
            if s.active and s.active not in s.tabs:
                s.active = s.tabs[-1] if s.tabs else None
            self._save()
            return s

    def delete(self, sid):
        """Remove a session and report what it owned, for the caller to release.

        Refuses the last one: with no session there is no current root and no
        place for a new tab to go.
        """
        with self._lock:
            if sid not in self._sessions:
                raise ValueError(f"no such session: {sid}")
            if len(self._sessions) == 1:
                raise ValueError("the last session can't be closed")
            s = self._sessions.pop(sid)
            if self._current == sid:
                self._current = next(iter(self._sessions))
            self._save()
            return s

    # --- membership ---

    def add_tab(self, path, sid=None):
        """Record a tab as belonging to a session (the current one by default)."""
        with self._lock:
            s = self._sessions.get(sid or self._current)
            if s is None:
                return None
            path = str(path)
            if path not in s.tabs:
                s.tabs.append(path)
            s.active = path
            self._save()
            return s

    def drop_tab(self, path, sid=None):
        """Remove a tab from one session (the persisted current one by default).

        A path may intentionally be open in several workspaces. Closing it in one
        must not silently remove it from all the others.
        """
        with self._lock:
            path = str(path)
            s = self._sessions.get(sid or self._current)
            if s is None:
                return False
            hit = path in s.tabs
            if hit:
                s.tabs.remove(path)
            if s.active == path:
                s.active = s.tabs[-1] if s.tabs else None
            if hit:
                self._save()
            return hit

    def rename_tab(self, old_path, new_path):
        """Replace a tab path everywhere it appears after a file rename."""
        with self._lock:
            old_path, new_path = str(old_path), str(new_path)
            changed = False
            for s in self._sessions.values():
                if old_path in s.document_data:
                    s.document_data[new_path] = s.document_data.pop(old_path)
                    changed = True
                if old_path in s.tabs:
                    s.tabs = [new_path if p == old_path else p for p in s.tabs]
                    # If the new path was already present, keep the first copy.
                    deduped = []
                    for p in s.tabs:
                        if p not in deduped:
                            deduped.append(p)
                    s.tabs = deduped
                    changed = True
                if s.active == old_path:
                    s.active = new_path
                    changed = True
            if changed:
                self._save()
            return changed

    def add_terminal(self, sid_of_term, sid=None):
        with self._lock:
            s = self._sessions.get(sid or self._current)
            if s is None:
                return None
            if sid_of_term not in s.terminals:
                s.terminals.append(sid_of_term)
            self._save()
            return s

    def drop_terminal(self, sid_of_term):
        with self._lock:
            hit = False
            for s in self._sessions.values():
                if sid_of_term in s.terminals:
                    s.terminals.remove(sid_of_term)
                    hit = True
            if hit:
                self._save()
            return hit

    def owns_tab(self, path):
        """The session a path belongs to, or None if it's loose."""
        with self._lock:
            path = str(path)
            for s in self._sessions.values():
                if path in s.tabs:
                    return s
            return None

    def prune(self, live_tabs, live_terminals):
        """Forget tabs and terminals that no longer exist.

        A restart drops every kernel and PTY, and files get deleted outside the
        app, so what was saved last time is a claim to check rather than trust.
        """
        with self._lock:
            live_tabs = {str(p) for p in live_tabs}
            live_terminals = set(live_terminals)
            changed = False
            for s in self._sessions.values():
                keep = [p for p in s.tabs if p in live_tabs]
                if keep != s.tabs:
                    s.tabs, changed = keep, True
                keep_t = [t for t in s.terminals if t in live_terminals]
                if keep_t != s.terminals:
                    s.terminals, changed = keep_t, True
                if s.active and s.active not in s.tabs:
                    s.active, changed = (s.tabs[-1] if s.tabs else None), True
            if changed:
                self._save()
