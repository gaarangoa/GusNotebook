import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from gusnotebook.app import create_app, close_app
from gusnotebook.environments import EnvironmentManager, inspect_packages


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.manager = EnvironmentManager(self.root / "environments.json", uv=sys.executable)

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def request(self, **values):
        return {"name": "analysis", "location": str(self.root), **values}

    def finish(self, job):
        self.manager.jobs[job["id"]]["_thread"].join(timeout=10)
        result = self.manager.get(job["id"], "workspace")
        self.assertIn(result["status"], {"ready", "failed", "cancelled"}, result)
        return result

    def fake_run(self, job, command, log=True):
        if "venv" in command:
            target = Path(job["path"])
            (target / "bin").mkdir()
            (target / "bin/python").symlink_to(sys.executable)
            (target / "pyvenv.cfg").write_text("home = test\n")
            return "Created environment\n"
        return json.dumps({"version": "3.12.0", "packages": [{"name": "ipykernel", "version": "7.0"}]})

    def test_creation_preserves_requirements_and_repository_arguments(self):
        repository = self.root / "local repo's source"
        repository.mkdir()
        (repository / "pyproject.toml").write_text('[project]\nname="sample"\nversion="1.0"\n')
        with patch.object(self.manager, "_run", side_effect=self.fake_run) as runner:
            job = self.manager.create(self.request(packages="numpy>=1,<3\nrequests[socks]==2.32.0",
                repositories=str(repository), editable=True), "workspace")
            result = self.finish(job)
        self.assertEqual(result["status"], "ready", result)
        command = runner.call_args_list[1].args[1]
        self.assertIn("numpy>=1,<3", command)
        self.assertIn("requests[socks]==2.32.0", command)
        self.assertEqual(command[command.index("--editable") + 1], str(repository))
        self.assertIn("ipykernel", command)
        self.assertEqual(command[command.index("--python") + 1], str(self.root / "analysis/bin/python"))
        reloaded = EnvironmentManager(self.root / "environments.json", uv=sys.executable)
        self.assertEqual(reloaded.registered()[0]["prefix"], str(self.root / "analysis"))

    def test_existing_directory_and_invalid_inputs_are_untouched(self):
        existing = self.root / "existing"
        existing.mkdir()
        sentinel = existing / "valuable.txt"
        sentinel.write_text("keep this")
        for body in (self.request(name="existing"), self.request(name="../escape"),
                     self.request(packages="--target /tmp/elsewhere"),
                     self.request(location="relative"),
                     self.request(repositories=str(self.root))):
            with self.subTest(body=body), self.assertRaises((ValueError, OSError)):
                self.manager.create(body, "workspace")
        self.assertEqual(sentinel.read_text(), "keep this")
        self.assertFalse((self.root / "analysis").exists())

    def test_install_failure_removes_only_the_new_environment(self):
        sentinel = self.root / "keep.txt"
        sentinel.write_text("keep this")

        def run(job, command, log=True):
            if "pip" in command:
                raise RuntimeError("No matching version was found")
            return self.fake_run(job, command, log)

        with patch.object(self.manager, "_run", side_effect=run):
            result = self.finish(self.manager.create(self.request(), "workspace"))
        self.assertEqual(result["status"], "failed")
        self.assertIn("No matching version", result["error"])
        self.assertFalse((self.root / "analysis").exists())
        self.assertEqual(sentinel.read_text(), "keep this")
        self.assertEqual(self.manager.registered(), [])

    def test_cancel_stops_the_process_and_cleans_its_environment(self):
        executable = self.root / "fake-uv"
        executable.write_text(f"#!{sys.executable}\nimport time\nprint('started', flush=True)\ntime.sleep(60)\n")
        executable.chmod(0o755)
        self.manager.uv = str(executable)
        job = self.manager.create(self.request(), "workspace")
        deadline = time.monotonic() + 5
        while "started" not in self.manager.get(job["id"], "workspace")["log"]:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        with self.assertRaises(ValueError):
            self.manager.cancel(job["id"], "other-workspace")
        self.manager.cancel(job["id"], "workspace")
        self.assertEqual(self.finish(job)["status"], "cancelled")
        self.assertFalse((self.root / "analysis").exists())

    def test_catalog_folder_is_independent_of_the_workspace_and_survives_restart(self):
        home = self.root / "Python setups"
        home.mkdir()
        self.manager.manage(dict(action="location", location=str(home)))
        with patch.object(self.manager, "_run", side_effect=self.fake_run):
            job = self.manager.create(dict(name="Training", description="Train on GPU"), "workspace")
            self.assertEqual(self.finish(job)["status"], "ready")
        restored = EnvironmentManager(self.manager.registry_path)
        self.addCleanup(restored.close)
        self.assertEqual(restored.location, home)
        saved = restored.lookup("training")
        self.assertEqual(saved["description"], "Train on GPU")
        self.assertEqual(saved["prefix"], str(home / "Training"))
        self.assertNotIn("packages", saved)
        self.assertEqual(restored.jobs_for("other-session"), [])
        with self.assertRaisesRegex(ValueError, "already exists"):
            restored.create(dict(name="TRAINING", location=str(self.root)), "another")
        restored.manage(dict(action="location", location=""))
        self.assertEqual(restored.location, self.root / "environments")
        self.assertFalse(restored.location.exists())
        self.assertEqual(restored.lookup("training"), saved)
        home.rename(self.root / "disconnected")
        self.assertFalse(restored.catalog()["environments"][0]["available"])
        with self.assertRaisesRegex(ValueError, "unavailable"):
            restored.lookup("Training")
        self.assertEqual(restored.registered(), [])

    def test_default_folder_and_names_are_reserved_before_installation(self):
        gate = threading.Event()
        def run(job, command, log=True):
            gate.wait(5)
            return self.fake_run(job, command, log)
        with patch.object(self.manager, "_run", side_effect=run):
            job = self.manager.create({"name": "Stats"}, "workspace")
            self.assertEqual(Path(job["path"]), self.root / "environments/Stats")
            try:
                with self.assertRaisesRegex(ValueError, "already exists"):
                    self.manager.create(self.request(name="stats"), "other")
                self.assertFalse((self.root / "stats").exists())
            finally:
                gate.set()
            self.assertEqual(self.finish(job)["status"], "ready")

    def test_existing_environment_edit_forget_and_duplicate_interpreter(self):
        added = self.manager.manage(dict(action="add", python=sys.executable, name="Kernel"))
        saved = added["environments"][0]
        self.assertEqual(saved["python"], str(Path(sys.executable).parent.resolve() / Path(sys.executable).name))
        with self.assertRaisesRegex(ValueError, "already in the catalog"):
            self.manager.manage(dict(action="add", python=str(Path(sys.executable).parent), name="Duplicate"))
        with patch("gusnotebook.environments.inspect_packages", side_effect=AssertionError):
            self.manager.manage(dict(action="edit", id=saved["id"], name="Research", description="Statistics"))
            self.assertEqual(self.manager.lookup("research")["description"], "Statistics")
            self.manager.manage(dict(action="remove", id=saved["id"]))
            self.assertEqual(self.manager.catalog()["environments"], [])
        self.assertTrue(Path(saved["python"]).exists())
        for value in ("relative", str(self.root / "missing")):
            with self.assertRaises(ValueError):
                self.manager.manage(dict(action="location", location=value))

    def test_legacy_registry_preserves_duplicate_labels_without_running_python(self):
        rows = [dict(label=".venv", python=f"/missing/{n}/bin/python", prefix=f"/missing/{n}") for n in (1,2)]
        self.manager.registry_path.write_text(json.dumps(rows))
        with patch("subprocess.run", side_effect=AssertionError):
            restored = EnvironmentManager(self.manager.registry_path)
            self.addCleanup(restored.close)
            catalog = restored.catalog()["environments"]
            self.assertEqual([r["label"] for r in catalog], [".venv", ".venv (2)"])
            self.assertEqual(len({r["id"] for r in catalog}), 2)
            self.assertEqual(json.loads(self.manager.registry_path.read_text()), rows)

    def test_packages_can_be_inspected_without_uv_or_pip(self):
        packages = inspect_packages(sys.executable)
        self.assertEqual(packages["version"], ".".join(map(str, sys.version_info[:3])))
        self.assertTrue(any(p["name"].lower() == "ipykernel" and p["version"] for p in packages["packages"]))
        folder = inspect_packages(str(Path(sys.executable).parent))
        self.assertEqual(folder["packages"], packages["packages"])


class EnvironmentApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.app = create_app({"WORK_DIR": str(self.root), "STATE_DIR": str(self.root / "state"),
                               "START_WATCHERS": False, "AUTH_TOKEN": "test-token"})
        self.client = self.app.test_client()
        self.client.post("/auth", headers={"Authorization": "Bearer test-token"})

    def tearDown(self):
        close_app(self.app)
        self.temp.cleanup()

    def test_environment_endpoints_require_authentication(self):
        anonymous = self.app.test_client()
        response = anonymous.post("/api/environments", json={"name": "test", "location": str(self.root)})
        self.assertEqual(response.status_code, 401)
        self.assertFalse((self.root / "test").exists())
        self.assertEqual(anonymous.get("/api/environments/packages", query_string={"python": sys.executable}).status_code, 401)
        self.assertEqual(self.client.get("/api/environments").status_code, 200)
        packages = self.client.get("/api/environments/packages", query_string={"python": sys.executable})
        self.assertEqual(packages.status_code, 200, packages.json)
        self.assertTrue(packages.json["packages"])

    def test_catalog_commands_and_prompt_are_host_local_and_on_demand(self):
        endpoint = "/api/environments/catalog"
        self.assertEqual(self.app.test_client().get(endpoint).status_code, 401)
        self.assertEqual(self.client.post("/api/prompt",json={"prompt":"hello"}).json["environment_context"], "")
        result = self.client.post(endpoint, json=dict(action="add", name="Analytics", description="numpy and friends",
                                                       python=sys.executable))
        self.assertEqual(result.status_code, 200, result.json)
        row = result.json["environments"][0]
        self.assertTrue(row["ipykernel"])
        self.assertNotIn("packages", row)
        context = self.client.post("/api/prompt",json={"prompt":"hello"}).json["environment_context"]
        self.assertIn("gusnb env list", context)
        self.assertNotIn("Analytics", context)
        self.assertNotIn("numpy", context)
        self.assertLess(len(context), 220)
        package = self.client.get("/api/environments/packages?name=analytics")
        self.assertEqual(package.json["label"], "Analytics")
        self.assertTrue(package.json["ipykernel"])
        self.assertEqual(self.client.post(endpoint, json=dict(action="remove", id=row["id"]),
                                          headers={"X-Terminal-Id":"agent"}).status_code, 403)
        self.assertEqual(self.client.post("/api/venv", json=dict(name="unknown")).status_code, 400)
        self.assertEqual(self.client.post("/api/venv", json=dict(name=[])).status_code, 400)

    def test_named_environment_selection_does_not_restart_a_live_kernel_implicitly(self):
        state = self.app.extensions["gusnotebook"]
        path = str(state.notebook_path)
        self.client.post("/api/environments/catalog", json=dict(action="add", name="Tools", python=sys.executable))
        kernel = state.kernels.get(path, cwd=self.root)
        before = Path(path).read_bytes()
        with patch.object(kernel, "is_alive", return_value=True), patch.object(kernel, "restart") as restart:
            with patch.object(kernel, "python", str(self.root / "different/bin/python")):
                reply = self.client.post("/api/venv", json=dict(name="Tools"))
                self.assertEqual(reply.status_code, 409, reply.json)
                self.assertEqual(Path(path).read_bytes(), before)
                restart.assert_not_called()
                reply = self.client.post("/api/venv", json=dict(name="Tools", restart=True))
                self.assertEqual(reply.status_code, 200, reply.json)
                restart.assert_called_once()
            restart.reset_mock()
            reply = self.client.post("/api/venv", json=dict(name="Tools"))
            self.assertEqual(reply.json["status"], "unchanged")
            restart.assert_not_called()

    def test_running_notebook_cannot_switch_environment(self):
        state = self.app.extensions["gusnotebook"]
        path = state.notebook_path
        before = path.read_bytes()
        lock = state.exec_locks[str(path)] = threading.Lock()
        lock.acquire()
        try:
            response = self.client.post("/api/venv", json={"python": sys.executable})
            self.assertEqual(response.status_code, 409, response.json)
            self.assertEqual(path.read_bytes(), before)
        finally:
            lock.release()


if __name__ == "__main__":
    unittest.main()
