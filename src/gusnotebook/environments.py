"""Host-local catalog of named Python environments and uv installation jobs."""

import codecs
from itertools import chain
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import uuid

from . import session_layout, venvs
from .persistence import atomic_write


PACKAGE_SCRIPT = """
import importlib.metadata as metadata
import json, sys
from urllib.parse import unquote, urlsplit
packages = []
for dist in metadata.distributions():
    name = dist.metadata.get('Name')
    if not name:
        continue
    local_path, editable = None, False
    try:
        direct = json.loads(dist.read_text('direct_url.json') or '{}')
        url = urlsplit(direct.get('url', ''))
        if url.scheme == 'file':
            local_path = unquote(url.path)
            editable = bool(direct.get('dir_info', {}).get('editable'))
    except (ValueError, TypeError, AttributeError):
        pass
    packages.append(dict(name=name, version=dist.version,
                         local_path=local_path, editable=editable))
print(json.dumps(dict(version='.'.join(map(str, sys.version_info[:3])),
                     packages=sorted(packages, key=lambda p: p['name'].lower()))))
"""


def uv_binary():
    candidates = [os.environ.get("GUSNOTEBOOK_UV"), shutil.which("uv"),
                  str(Path(sys.executable).parent / "uv"),
                  str(Path.home() / ".local/bin/uv")]
    return next((str(Path(path).expanduser()) for path in candidates
                 if path and Path(path).expanduser().is_file()
                 and os.access(Path(path).expanduser(), os.X_OK)), None)


def _lines(value, label):
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list) or any(not isinstance(line, str) for line in value):
        raise ValueError(f"{label} must contain one entry per line")
    lines = [line.strip() for line in value if line.strip() and not line.lstrip().startswith("#")]
    if len(lines) > 200 or sum(map(len, lines)) > 20000:
        raise ValueError(f"Too many {label.lower()}; use at most 200 entries")
    if any(line.startswith("-") or any(c in line for c in "\0\r\n") for line in lines):
        raise ValueError(f"Enter {label.lower()}, without command-line options")
    return list(dict.fromkeys(lines))


def _interpreter(path):
    if not isinstance(path, str) or not path.strip():
        raise ValueError("Choose an environment or Python interpreter")
    path = Path(os.path.expanduser(path.strip()))
    if not path.is_absolute():
        raise ValueError("Environment paths must be absolute")
    if path.is_dir() and path.name.lower() in {"bin", "scripts"}:
        path = path.parent
    # Canonicalize the directory, never the interpreter symlink inside a venv.
    path = path.resolve() if path.is_dir() else path.parent.resolve() / path.name
    info = venvs.describe(path, probe=False)
    if not info:
        raise ValueError(f"No Python interpreter found in {path}")
    return info


def _package_result(info, output):
    try:
        data = json.loads(output)
        packages = data["packages"]
        return {**info, "version": data["version"], "packages": packages,
                "ipykernel": any(p["name"].lower() == "ipykernel" for p in packages)}
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("The interpreter returned an unreadable package list") from exc


def inspect_packages(path):
    """Read the selected interpreter's metadata; pip and uv are not required."""
    info = _interpreter(path)
    try:
        result = subprocess.run([info["python"], "-I", "-c", PACKAGE_SCRIPT],
                                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Could not inspect this environment: {exc}") from exc
    if result.returncode:
        raise ValueError("Could not list installed packages: " + result.stderr[-2000:])
    return _package_result(info, result.stdout)


def _label(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 120
            or not value.isprintable() or value.strip().startswith("-")):
        raise ValueError("Give the environment a short, printable name.")
    return value.strip()


def _description(value):
    if not isinstance(value, str) or len(value) > 240 or (value and not value.isprintable()):
        raise ValueError("Use a single line of up to 240 characters for the description.")
    return value.strip()


def _folder(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("Choose an environment folder.")
    path = Path(os.path.expanduser(value.strip()))
    if not path.is_absolute():
        raise ValueError("The location must be an absolute folder path")
    return path.resolve()


class EnvironmentManager:
    def __init__(self, registry_path, uv=None, publish=None):
        self.registry_path = Path(registry_path)
        self.location_path = self.registry_path.with_name("environment-location.json")
        self.location = None  # An unset preference follows the requesting session.
        self.publish = publish
        self.uv = uv or uv_binary()
        self._lock = threading.RLock()
        self._closed = False
        self.jobs = {}
        self._reservations = {}
        self._registered = []
        self._load_error = None
        try:
            if self.location_path.exists():
                saved = json.loads(self.location_path.read_text())
                self.location = None if saved == "" else _folder(saved)
            rows = json.loads(self.registry_path.read_text()) if self.registry_path.exists() else []
            if not isinstance(rows, list):
                raise ValueError()
            # Older uv jobs recorded only paths, version and label. Preserve even
            # offline environments and disambiguate repeated names like .venv.
            for row in rows:
                if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("python", "prefix")):
                    raise ValueError()
                row.setdefault("id", uuid.uuid5(uuid.NAMESPACE_URL, row["python"]).hex)
                row.setdefault("description", "")
                label = _label(row.get("label") or Path(row["prefix"]).name)
                suffix = 1
                name = label
                while any(old["label"].casefold() == name.casefold() for old in self._registered):
                    suffix += 1
                    name = f"{label[:110]} ({suffix})"
                row["label"] = name
                self._registered.append(row)
        except (OSError, ValueError):
            self._load_error = "Cannot read the environment catalog. Check its settings files before editing."

    def _check(self):
        if self._load_error:
            raise ValueError(self._load_error)

    @staticmethod
    def _online(row):
        python = Path(row["python"])
        return python.is_file() and os.access(python, os.X_OK)

    def registered(self):
        with self._lock:
            return [dict(row) for row in self._registered if self._online(row)]

    def catalog(self):
        with self._lock:
            self._check()
            return dict(location=str(self.location or ""),
                        environments=[dict(row, available=self._online(row)) for row in self._registered])

    def hint(self):
        # Sent on each agent turn. Keep package inventories and paths on demand.
        return ("Use `gusnb env list`, `gusnb env info NAME`, `gusnb -n NOTEBOOK env use NAME`. "
                "Ask before restarting. Create Python envs only via `gusnb env create [--package PKG]` "
                "or `gusnb project prepare`. Avoid local .venv.\n")

    def lookup(self, name):
        key = _label(name).casefold()
        with self._lock:
            self._check()
            for row in self._registered:
                if row["label"].casefold() == key:
                    if not self._online(row):
                        raise ValueError("This environment is unavailable. Check its path or reconnect its drive.")
                    return dict(row)
        raise ValueError("No environment with that name. See gusnb env list.")

    def _check_name(self, label, exclude=None):
        self._check()
        if any(row["id"] != exclude and row["label"].casefold() == label.casefold()
               for row in self._registered) or any(
                path.name.casefold() == label.casefold() for path in self._reservations):
            raise ValueError("An environment with this name already exists. Choose another name.")

    def _save(self, rows):
        atomic_write(self.registry_path, json.dumps(rows), mode=0o600)
        self._registered = rows

    def _changed(self):
        if self.publish:
            self.publish("environments_changed")

    def manage(self, body):
        action = body.get("action")
        if action == "location":
            path = None if body.get("location") == "" else _folder(body.get("location"))
            if path and (not path.is_dir() or not os.access(path, os.W_OK | os.X_OK)):
                raise ValueError("Choose an existing writable folder on this computer.")
            with self._lock:
                self._check()
                atomic_write(self.location_path, json.dumps(str(path or "")), mode=0o600)
                self.location = path
        elif action in ("add", "edit", "remove"):
            key = body.get("id") if action != "add" else None
            if action != "remove":
                name = _label(body.get("name"))
                note = _description(body.get("description", ""))
            # Only run an existing interpreter when a user explicitly adds it.
            # Renaming, listing and forgetting entries never execute their Python.
            if action == "add":
                with self._lock:
                    self._check_name(name)
                info = inspect_packages(body.get("python"))
            with self._lock:
                self._check()
                rows = list(self._registered)
                old = next((r for r in rows if r["id"] == key), None)
                if action != "add" and not old:
                    raise ValueError("That environment is no longer in the catalog.")
                if action != "remove":
                    self._check_name(name, key)
                if action == "remove":
                    rows.remove(old)
                elif action == "edit":
                    rows[rows.index(old)] = dict(old, label=name, description=note)
                else:
                    if any(venvs.identity(r) == venvs.identity(info) for r in rows):
                        raise ValueError("This interpreter is already in the catalog.")
                    rows.append(dict(id=uuid.uuid4().hex, label=name, description=note,
                                     **{k: info[k] for k in ("python", "prefix", "version", "ipykernel")}))
                self._save(rows)
        else:
            raise ValueError("Unknown environment catalog action.")
        self._changed()
        return self.catalog()

    def _next_path(self, title, root):
        self._check()
        parent = self.location or _folder(str(root))
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError(f"Environment folder is unavailable or not writable: {parent}")
        # Leave room in the catalog label and the filename for the version.
        stem = session_layout.folder_name(title)[:100].encode()[:220].decode(errors="ignore").rstrip(" .-")
        prefix = stem.casefold() + "-v"
        # Include forgotten directories, renamed/offline records and concurrent
        # jobs. Never fill a gap between versions.
        names = [p.name for p in self._reservations]
        for row in self._registered:
            names.extend((row["label"], Path(row["prefix"]).name))
        highest = 0
        with os.scandir(parent) as entries:
            for name in chain(names, (entry.name for entry in entries)):
                key = unicodedata.normalize("NFC", name).casefold()
                if key.startswith(prefix) and key[len(prefix):].isdecimal():
                    highest = max(highest, int(key[len(prefix):]))
        return parent / _label(f"{stem}-v{highest + 1}")

    def destination(self, session):
        with self._lock:
            try:
                target = self._next_path(session.name, session.root)
                return dict(location=str(target.parent), suggested_name=target.name)
            except (OSError, ValueError) as exc:
                # A disconnected drive should not prevent using other interpreters.
                return dict(location=str(self.location or session.root), suggested_name="", location_error=str(exc))

    def reserve(self, title, root):
        """Reserve one version for a regular install or a linked project."""
        with self._lock:
            if self._closed:
                raise ValueError("GusNotebook is shutting down")
            for _ in range(10):
                target = self._next_path(title, root)
                try:
                    target.mkdir(mode=0o700)
                except FileExistsError:  # Another creator won the race.
                    continue
                self._reservations[target] = target.stat()
                return target
            raise ValueError("Could not reserve a new environment version. Check the folder and retry.")

    def discard(self, target):
        with self._lock:
            original = self._reservations.pop(target, None)
        try:
            if original and os.path.samestat(original, target.lstat()):
                shutil.rmtree(target)
        except FileNotFoundError:
            pass

    def register_created(self, target, info, description=""):
        with self._lock:
            if not os.path.samestat(self._reservations[target], target.lstat()):
                raise ValueError("The environment folder changed during creation.")
            entry = dict(id=uuid.uuid4().hex, label=target.name, prefix=str(target),
                         description=description, python=info["python"], version=info["version"],
                         ipykernel=info["ipykernel"])
            if any(venvs.identity(r) == venvs.identity(entry) for r in self._registered):
                raise ValueError("This interpreter is already in the catalog.")
            self._save([*self._registered, entry])
            del self._reservations[target]

    def create(self, body, session):
        if not self.uv:
            raise ValueError("uv is not installed on this machine. Install uv and restart GusNotebook.")
        note = _description(body.get("description", ""))
        requirements = _lines(body.get("packages", ""), "Packages")
        repositories = []
        for raw in _lines(body.get("repositories", ""), "Local repository paths"):
            path = Path(raw).expanduser()
            if not path.is_absolute() or not path.is_dir():
                raise ValueError(f"Local repository must be an existing absolute folder: {raw}")
            if not any((path / file).is_file() for file in ("pyproject.toml", "setup.py")):
                raise ValueError(f"{path.name} needs a pyproject.toml or setup.py to install")
            repositories.append(str(path.resolve()))
        python = body.get("python") or sys.executable
        if not isinstance(python, str) or python.startswith("-") or "\0" in python:
            raise ValueError("Choose a Python version or interpreter path")
        editable = body.get("editable", True)
        if not isinstance(editable, bool):
            raise ValueError("Editable must be true or false")
        with self._lock:
            if sum(job["status"] in {"creating", "installing", "inspecting"} for job in self.jobs.values()) >= 2:
                raise ValueError("Two environments are already being created; wait for one to finish")
            # Older clients submit per-job paths and names. Only the saved
            # preference and server-side session may choose the destination.
            target = self.reserve(session.name, session.root)
            job = {"id": uuid.uuid4().hex, "session": session.id, "name": target.name,
                   "path": str(target), "description": note, "status": "creating", "log": "", "error": None,
                   "created": time.time(), "environment": None,
                   "_cancel": threading.Event(), "_process": None}
            self.jobs[job["id"]] = job
            for key in list(self.jobs)[:-20]:
                if self.jobs[key]["status"] in {"ready", "failed", "cancelled"}:
                    self.jobs.pop(key)
            thread = threading.Thread(target=self._create, args=(job, python, requirements,
                                      repositories, editable), daemon=True,
                                      name="gusnb-env-" + job["id"][:8])
            job["_thread"] = thread
            try:
                thread.start()
            except RuntimeError:
                self.jobs.pop(job["id"])
                self.discard(target)
                raise
            return self._view(job)

    @staticmethod
    def _view(job):
        return {key: value for key, value in job.items() if not key.startswith("_")}

    def get(self, job_id, session):
        with self._lock:
            job = self.jobs.get(job_id)
            if not job or job["session"] != session:
                raise ValueError("No such environment creation in this workspace")
            return self._view(job)

    def jobs_for(self, session):
        with self._lock:
            return [self._view(job) for job in reversed(list(self.jobs.values()))
                    if job["session"] == session]

    def _update(self, job, **values):
        with self._lock:
            job.update(values)

    @staticmethod
    def _kill(process):
        if process and process.poll() is None:
            try:
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
            except ProcessLookupError:
                pass

    def cancel(self, job_id, session):
        with self._lock:
            self.get(job_id, session)
            job = self.jobs[job_id]
            if job["status"] not in {"ready", "failed", "cancelled"}:
                job["_cancel"].set()
                self._kill(job["_process"])
            return self._view(job)

    def _run(self, job, command, log=True):
        environment = dict(os.environ)
        for key in ("UV_SYSTEM_PYTHON", "UV_TARGET", "UV_PREFIX", "UV_VENV_CLEAR", "UV_PROJECT_ENVIRONMENT",
                    "UV_VENV_ALLOW_EXISTING", "PYTHONPATH", "PYTHONHOME"):
            environment.pop(key, None)
        with self._lock:
            if job["_cancel"].is_set():
                raise RuntimeError("Environment creation cancelled")
            process = subprocess.Popen(command, cwd=str(Path(job["path"]).parent),
                env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=os.name == "posix")
            job["_process"] = process
        timed_out = threading.Event()

        def expire():
            timed_out.set()
            self._kill(process)

        timer = threading.Timer(900, expire)
        timer.daemon = True
        timer.start()
        output = ""
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            with process.stdout:
                while True:
                    chunk = os.read(process.stdout.fileno(), 4096)
                    if not chunk:
                        break
                    text = decoder.decode(chunk)
                    output = (output + text)[-2000000:]
                    if log:
                        with self._lock:
                            job["log"] = (job["log"] + text)[-100000:]
            code = process.wait()
            if job["_cancel"].is_set():
                raise RuntimeError("Environment creation cancelled")
            if timed_out.is_set():
                raise RuntimeError("The command exceeded 15 minutes; creation stopped")
            if code:
                raise RuntimeError(output.strip()[-3000:] or f"Command exited with status {code}")
            return output
        finally:
            timer.cancel()
            self._kill(process)
            process.wait()
            self._update(job, _process=None)

    def _create(self, job, python, requirements, repositories, editable):
        target = Path(job["path"])
        uv = [self.uv, "--no-config", "--color", "never", "--no-progress"]
        try:
            self._run(job, uv + ["venv", "--no-project", "--python", python,
                                "--prompt", job["name"], str(target)])
            info = _interpreter(str(target))
            self._update(job, status="installing")
            command = uv + ["pip", "install", "--python", info["python"]]
            for path in repositories:
                command.extend(["--editable", path] if editable else [path])
            command.extend(["ipykernel", *requirements])
            self._run(job, command)
            self._update(job, status="inspecting")
            output = self._run(job, [info["python"], "-I", "-c", PACKAGE_SCRIPT], log=False)
            result = _package_result(info, output)
            with self._lock:
                if job["_cancel"].is_set():
                    raise RuntimeError("Environment creation cancelled")
                self.register_created(target, result, job["description"])
                job.update(status="ready", environment=result)
        except Exception as exc:
            error = str(exc)
            try:
                self.discard(target)
            except OSError as cleanup:
                error += f"\nCould not remove incomplete environment {target}: {cleanup}"
            self._update(job, status="cancelled" if job["_cancel"].is_set() else "failed", error=error)

        else:
            self._changed()

    def close(self):
        with self._lock:
            self._closed = True
            jobs = list(self.jobs.values())
            for job in jobs:
                self.cancel(job["id"], job["session"])
        deadline = time.monotonic() + 5
        for job in jobs:
            job["_thread"].join(timeout=max(0, deadline - time.monotonic()))
