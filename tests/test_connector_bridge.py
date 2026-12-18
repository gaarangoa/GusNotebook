"""Exercise two independent state directories over the tunnel transport, without external services."""

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from werkzeug.serving import make_server

from gusnotebook.app import create_app, close_app
from gusnotebook.connector_auth import ConnectorError
from gusnotebook.connector_bridge import ConnectorForward
from gusnotebook.connectors import Connectors
from gusnotebook.sessions import SessionStore
from test_connectors import serve


class ConnectorSharingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.mcp = serve()
        self.addCleanup(self.mcp.server_close)
        self.addCleanup(self.mcp.shutdown)
        state = self.root / "local"
        state.mkdir()
        store = SessionStore(state / "sessions.json")
        store.create("Laptop private session", state)
        self.local = Connectors(state / "connectors.json", store=store)
        self.addCleanup(self.local.relay.close)
        self.local.add("demo", self.mcp.url + "/auth")
        self.local.token("demo", self.mcp.url + "/auth", "test-key")
        self.app = create_app(dict(TESTING=True, START_WATCHERS=False, AUTH_REQUIRED=False,
                                   WORK_DIR=self.root, STATE_DIR=self.root / "remote", PREVIEW_SINGLE_PORT=True))
        self.addCleanup(close_app, self.app)
        self.remote = self.app.extensions["gusnotebook"].connectors
        self.session = self.remote.store.current()
        self.server = make_server("127.0.0.1", 0, self.app, threaded=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def connect(self):
        bridge = ConnectorForward(self.server.server_port, self.local)
        self.addCleanup(bridge.close)
        self.assertTrue(bridge.ready.wait(8))
        self.assertTrue(bridge.connected, bridge.error)
        return bridge

    def change(self, action, name="demo"):
        item = next(row for row in self.remote.records() if row["name"] == name)
        self.remote.change(name, action, self.session.id, share_id=item["share_id"])

    def request(self, agent="codex", name="demo", tool="hello"):
        config = self.remote.servers(agent)["gusnb_" + name]
        env = self.remote.environment(agent)
        token = next(value for key, value in env.items() if key in str(config))
        payload = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=tool, arguments={"studyId":"test"}))
        return Request(config["url"], json.dumps(payload).encode(),
                       headers={"Content-Type":"application/json", "Authorization":"Bearer " + token})

    def test_independent_sessions_and_reconnect(self):
        self.local.change("demo", "disable")
        bridge = self.connect()
        self.assertEqual(bridge.count, 1)
        row, = self.remote.records()
        self.assertTrue(row["inherited"])
        self.assertFalse(row["enabled"])
        self.assertNotIn("credential", row)
        self.assertEqual(self.remote.servers("claude"), {})
        self.assertFalse(self.remote.path.exists())
        self.assertNotIn("Laptop private session", [s.name for s in self.remote.store.all()])
        self.change("enable")
        second = self.remote.store.create("Remote only", self.root, switch=False)
        self.assertFalse(self.remote.records(second.id)[0]["enabled"])
        restored = SessionStore(self.remote.store.path)
        self.assertIn(row["share_id"], restored.get(self.session.id).inherited_connectors)
        self.assertFalse(restored.get(second.id).inherited_connectors)
        self.assertFalse(self.remote.servers("pi", second.id))
        self.assertFalse(self.local.records()[0]["enabled"])
        self.change("save-results")
        for agent in ("claude", "pi", "codex"):
            req = self.request(agent)
            with urlopen(req, timeout=6) as r:
                self.assertIn(b"Hello from the connector", r.read())
            self.assertEqual(self.mcp.requests[-1][-1], "Bearer test-key")
        events = list(self.remote.history.recent(self.session))
        self.assertEqual(len(events), 3)
        self.assertTrue(all(e["saved"] for e in events))
        self.assertFalse(list(self.local.history.recent(self.local.store.current())))
        self.assertNotIn("test-key", str(self.remote.records()) + str(self.remote.environment("pi")))
        self.assertNotIn("test-key", self.remote.store.path.read_text())
        with self.assertRaises(HTTPError) as exc:
            urlopen(self.request(tool="denied"), timeout=5)
        self.assertEqual(exc.exception.code, 403)
        self.assertEqual(self.remote.records()[0]["status"], "verified")
        bridge.close()
        self.wait_empty()
        self.connect()
        self.assertTrue(self.remote.records()[0]["enabled"])
        self.assertFalse(self.remote.records(second.id)[0]["enabled"])
        with self.assertRaises(HTTPError):
            urlopen(req, timeout=5)
        fresh = self.request()
        self.change("disable")
        with self.assertRaises(HTTPError):
            urlopen(fresh, timeout=5)
        self.assertFalse(self.remote.servers("codex"))
        self.assertTrue(self.local.credentials.available(self.local._load()["demo"]))

    def wait_empty(self):
        for _ in range(100):
            if not any(row.get("inherited") for row in self.remote.records()):
                return
            time.sleep(.05)
        self.fail("Inherited connectors still visible")

    def test_collision_and_live_removal(self):
        self.remote.add("demo", self.mcp.url + "/mcp")
        self.connect()
        row, = self.remote.records()
        self.assertNotIn("inherited", row)
        self.assertTrue(row["enabled"])
        self.local.add("events", self.mcp.url + "/stream")
        for _ in range(100):
            if len(self.remote.records()) == 2:
                break
            time.sleep(.05)
        self.change("enable", "events")
        with urlopen(self.request("pi", "events"), timeout=6) as response:
            self.assertEqual(response.headers.get_content_type(), "text/event-stream")
            self.assertIn(b"Hello from the connector", response.read())
        self.assertEqual(next(self.remote.history.recent(self.session))["status"], "completed")
        with self.assertRaises(ConnectorError):
            self.change("remove", "events")
        self.local.change("events", "remove")
        self.wait_empty()
        self.assertIn("gusnb_demo", self.remote.servers("codex"))

    def test_tunnel_only(self):
        self.app.config["PREVIEW_SINGLE_PORT"] = False
        bridge = ConnectorForward(self.server.server_port, self.local)
        self.addCleanup(bridge.close)
        self.assertTrue(bridge.ready.wait(8))
        self.assertFalse(bridge.connected)
        self.assertFalse(self.remote.records())

    def test_remote_document_limits_and_single_provider(self):
        self.connect()
        other = ConnectorForward(self.server.server_port, self.local)
        self.addCleanup(other.close)
        self.assertTrue(other.ready.wait(8))
        self.assertFalse(other.connected)
        self.assertIn("already sharing", other.error)
        self.change("enable")
        path = str(self.root / "report.html")
        self.remote.store.add_tab(path, self.session.id)
        self.remote.store.set_document_data(self.session.id, path, [dict(path=str(self.root), folder=True)])
        before = len(self.mcp.requests)
        with self.assertRaises(HTTPError) as denied:
            urlopen(self.request(), timeout=5)
        self.assertEqual(denied.exception.code, 403)
        self.assertEqual(len(self.mcp.requests), before)
        self.remote.store.set_document_data(self.session.id, path, [])
        with urlopen(self.request(), timeout=5) as result:
            self.assertEqual(result.status, 200)
