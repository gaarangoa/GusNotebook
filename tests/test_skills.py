"""Workspace skill choices reach each agent turn without modifying user text."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from gusnotebook import sessions, skills, terminals
from gusnotebook.app import close_app, create_app


class SkillPromptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = {"WORK_DIR": tmp.name, "STATE_DIR": str(self.root / "state"),
                       "START_WATCHERS": False, "AUTH_TOKEN": "test"}
        self.start()
        self.addCleanup(lambda: close_app(self.app))

    def start(self):
        self.app = create_app(self.config)
        self.client = self.app.test_client()
        self.client.environ_base["HTTP_AUTHORIZATION"] = "Bearer test"
        self.store = self.app.extensions["gusnotebook"].store
        self.sid = self.store.current().id

    def save(self, name, body, **fields):
        response = self.client.post("/api/skills", json=dict(name=name, body=body, **fields))
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def select(self, key, enabled=True, session=None):
        response = self.client.post("/api/sessions/" + (session or self.sid),
                                    json={"skill": {"id": key, "enabled": enabled}})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["enabled_skills"]

    def prompt(self, session=None):
        response = self.client.post("/api/prompt", json={"prompt": "Summarize the data"},
                                    headers={"X-Session-Id": session or self.sid})
        self.assertEqual(response.status_code, 200, response.json)
        return response.json["skill_context"]

    def turn_off_all(self):
        for key in self.store.get(self.sid).enabled_skills:
            self.select(key, False)

    def test_defaults_and_distinct_session_choices_survive_a_restart(self):
        ids = {s["id"] for s in self.client.get("/api/skills").json["skills"]}
        self.assertIn("d3-visualization", ids)
        self.assertIn("html-slide-deck", ids)
        self.assertEqual(set(self.store.get(self.sid).enabled_skills), ids)
        self.assertIn("d3-visualization", self.prompt())
        self.assertIn("html-slide-deck", self.prompt())
        self.turn_off_all()
        self.assertEqual(self.prompt(), "")
        other = self.client.post("/api/sessions", json={"name": "Other"}).json
        self.assertEqual(set(other["enabled_skills"]), ids)
        self.select("d3-visualization", False, session=other["id"])
        first = self.sid
        close_app(self.app)
        self.start()
        self.assertEqual(self.store.get(first).enabled_skills, [])
        self.assertEqual(self.prompt(first), "")
        self.assertNotIn("d3-visualization", self.prompt(other["id"]))
        self.assertIn("html-slide-deck", self.prompt(other["id"]))
        self.save("Shared", "Use exact units.")
        self.assertEqual(self.store.get(first).enabled_skills, ["shared"])
        self.assertIn("Use exact units.", self.prompt(other["id"]))
        self.assertNotIn("d3-visualization", self.prompt(other["id"]))

    def test_legacy_empty_defaults_migrate_once_and_custom_selections_survive(self):
        path = self.root / "old-sessions.json"
        path.write_text(json.dumps({"sessions": [
            {"id": "legacy"}, {"id": "empty", "enabled_skills": []},
            {"id": "custom", "enabled_skills": ["b"]}]}))
        store = sessions.SessionStore(path)
        store.sync_skills(["a", "b"])
        self.assertEqual(store.get("legacy").enabled_skills, ["a", "b"])
        self.assertEqual(store.get("empty").enabled_skills, ["a", "b"])
        self.assertEqual(store.get("custom").enabled_skills, ["b"])
        store.set_skill_enabled("custom", "b", False)
        store = sessions.SessionStore(path)
        store.sync_skills(["a", "b", "c"])
        self.assertEqual(store.get("custom").enabled_skills, ["c"])

    def test_selection_reads_current_markdown_each_turn(self):
        self.turn_off_all()
        first = self.save("Style", "Write in Spanish.", description="When reporting results")
        body = "Preserve α.\n\n```python\nanswer = 42\n```\n\nExplain uncertainty."
        self.save("Data checks", body)
        self.assertIn("Write in Spanish.", self.prompt())
        self.assertEqual(self.select("style"), ["style", "data-checks"])
        context = self.prompt()
        self.assertEqual(context.count("Write in Spanish."), 1)
        self.assertIn("When reporting results", context)
        self.assertIn(body, context)
        self.assertNotIn("csv-peek", context)
        self.assertEqual(self.client.get("/api/history").json["groups"][0]["prompt"],
                         "Summarize the data")
        Path(first["path"]).write_text("Write in French.", encoding="utf-8")
        self.select("data-checks", False)
        updated = self.prompt()
        self.assertIn("Write in French.", updated)
        self.assertNotIn("Spanish", updated)
        self.assertNotIn(body, updated)
        Path(first["path"]).unlink()
        self.assertEqual(self.prompt(), "")

    def test_selection_is_local_and_persists_across_rename_and_delete(self):
        self.save("Review", "Check units.")
        other = self.store.create("Other", self.root).id
        self.select("review", False, session=other)
        self.assertNotIn("Check units.", self.prompt(other))
        self.assertIn("Check units.", self.prompt())
        self.save("Audit", "Check totals.", id="review")
        saved = sessions.SessionStore(self.store.path)
        self.assertIn("audit", saved.get(self.sid).enabled_skills)
        self.assertNotIn("audit", saved.get(other).enabled_skills)
        self.assertIn("Check totals.", self.prompt())
        self.assertNotIn("Check totals.", self.prompt(other))
        self.assertTrue(self.client.delete("/api/skills/audit").json["deleted"])
        self.assertNotIn("audit", self.store.get(self.sid).enabled_skills)
        self.save("Audit", "Different skill.")
        for sid in (self.sid, other):
            self.assertIn("Different skill.", self.prompt(sid))

    def test_rejects_invalid_selection(self):
        before = self.prompt()
        for change in ({"id": "unknown", "enabled": True}, {"id": "csv-peek", "enabled": "false"},
                       {"id": "../csv-peek", "enabled": True}, None):
            response = self.client.post("/api/sessions/" + self.sid, json={"skill": change})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.prompt(), before)

    def test_preference_write_failure_restores_previous_selection(self):
        with patch("gusnotebook.sessions.os.replace", side_effect=OSError("disk full")):
            response = self.client.post("/api/sessions/" + self.sid,
                                        json={"skill": {"id": "d3-visualization", "enabled": False}})
        self.assertEqual(response.status_code, 400)
        self.assertIn("Could not save", response.json["error"])
        self.assertIn("d3-visualization", self.prompt())
        self.assertIn("d3-visualization", sessions.SessionStore(self.store.path).get(self.sid).enabled_skills)

    def test_deck_template_follows_renames_and_deletion_only_removes_the_copy(self):
        self.turn_off_all()
        self.select("html-slide-deck")
        self.assertNotIn("D3", self.prompt())
        entry = self.save("My deck", "Use [template](assets/deck.html)", id="html-slide-deck")
        asset = Path(entry["path"]).parent / "assets/deck.html"
        original = skills.BUNDLED_DIR / "html-slide-deck/assets/deck.html"
        self.assertEqual(asset.read_bytes(), original.read_bytes())
        self.assertIn("my-deck", self.prompt())
        page = self.client.get('/api/agent-skills', query_string={'id': 'my-deck'})
        self.assertIn(str(asset), page.json['text'])
        with self.app.app_context():
            args = skills.plugin_args()
            self.addCleanup(skills.release_plugin, args[1])
            manual = Path(args[1]) / "skills/my-deck/SKILL.md"
            self.assertIn(str(asset), manual.read_text())
        self.assertTrue(self.client.delete("/api/skills/my-deck").json["deleted"])
        self.assertIn("notebook-skills:my-deck", skills.plugin_commands(args))
        skills.release_plugin(args[1])
        self.assertEqual(skills.plugin_commands(args), {})
        self.assertFalse(asset.exists())
        self.assertTrue(original.exists())
        self.assertEqual(self.prompt(), "")

    def test_inline_ai_only_receives_checked_skills_shared_with_it(self):
        self.save("Private", "Terminal only")
        cell = self.client.post("/api/cells", json={"source": "Chart this"}).json

        def inline():
            with patch("gusnotebook.llm.generate", return_value={"code": "print(1)"}) as generate:
                response = self.client.post(f"/api/cells/{cell['id']}/ai", json={"prompt": "Plot this."})
                self.assertEqual(response.status_code, 200, response.json)
                return generate.call_args.kwargs["skill_context"]

        self.assertIn("window.d3", inline())
        self.assertIn("Python cell style", inline())
        self.select("d3-visualization", False)
        self.select("notebook-python", False)
        self.assertEqual(inline(), "")
        self.select("d3-visualization")
        context = inline()
        self.assertIn("window.d3", context)
        self.assertNotIn("Terminal only", context)
        self.assertNotIn("assets/deck.html", context)
        self.assertNotIn("project-notebooks", context)
        self.assertNotIn("Python cell style", context)
        self.select("notebook-python")
        self.assertIn("Python cell style", inline())
        self.select("notebook-python", False)
        self.save("Charts", "Use a green palette", id="d3-visualization")
        self.assertIn("Use a green palette", inline())
        self.save("Charts", "Use blue", id="charts", scope="agents")
        self.assertEqual(inline(), "")
        self.assertIn("Use blue", self.prompt())
        self.assertEqual(self.client.post("/api/skills", json={"name": "Bad", "scope": "other"}).status_code, 400)

    def test_removing_the_last_skill_keeps_the_library_empty_on_restart(self):
        entries = self.client.get("/api/skills").json["skills"]
        self.assertTrue(entries)
        for entry in entries:
            self.assertTrue(self.client.delete("/api/skills/" + entry["id"]).json["deleted"])
        with self.app.app_context():
            skills.install_starters()
        self.assertEqual(self.client.get("/api/skills").json["skills"], [])
        self.assertEqual(self.save("New skill", "Give examples.")["id"], "new-skill")

    def test_stale_editor_cannot_recreate_or_overwrite_another_skill(self):
        self.save("First", "Original")
        second = self.save("Second", "Keep this.")
        self.assertTrue(self.client.delete("/api/skills/first").json["deleted"])
        for name in ("First", "Second"):
            response = self.client.post("/api/skills", json={"id": "first", "name": name, "body": "Stale"})
            self.assertEqual(response.status_code, 400)
        entries = self.client.get("/api/skills").json["skills"]
        self.assertIn(second, entries)
        self.assertNotIn("first", [entry["id"] for entry in entries])

    def test_stale_hook_cannot_inherit_the_last_used_session(self):
        self.select("csv-peek")
        response = self.client.post("/api/prompt", json={"prompt": "Read the file"},
                                    headers={"X-Session-Id": "deleted-session"})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("skill_context", response.json)

    def test_large_skills_leave_room_for_project_and_cell_context(self):
        self.turn_off_all()
        self.save("First", "a" * skills.MAX_BYTES)
        second = self.save("Second", "b" * skills.MAX_BYTES)
        self.select("first")
        self.select("second")
        result = self.prompt()
        self.assertLessEqual(len(result), skills.MAX_AGENT_CHARS)
        self.assertIn('first, second', result)
        self.assertNotIn("a" * 100, result)
        self.assertNotIn(second["path"], result)
        page = self.client.get('/api/agent-skills?id=first').json
        self.assertEqual(page['text'], 'a' * 4096)
        self.assertEqual(page['next_offset'], 4096)
        last = self.client.get('/api/agent-skills?id=first&offset=65530').json
        self.assertEqual(last, {'text': 'aaaaaa', 'next_offset': None})
        self.select('first', False)
        self.assertEqual(self.client.get('/api/agent-skills?id=first').status_code, 400)

    def test_claude_slash_commands_cannot_auto_load_unchecked_skills(self):
        skill = self.save("Custom", "Custom instructions.", description="Charts: compare groups")
        self.select("custom", False)
        original = Path(skill["path"])
        content = original.read_text()
        with self.app.app_context():
            args = terminals.command_for("claude")
        terminal = terminals.Session("test", self.root, command=args)
        self.addCleanup(terminal.close)
        plugin = Path(args[args.index("--plugin-dir") + 1])
        for path in (plugin / "skills").glob("*/SKILL.md"):
            front = path.read_text().split("---", 2)[1]
            self.assertIs(yaml.safe_load(front)["disable-model-invocation"], True)
        self.assertIn(skill["body"], (plugin / "skills/custom/SKILL.md").read_text())
        terminal.close()
        self.assertFalse(plugin.exists())
        self.assertEqual(original.read_text(), content)
