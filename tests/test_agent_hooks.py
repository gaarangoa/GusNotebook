"""Prompt hooks emit one JSON response, including mixed project/cell context."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gusnotebook import terminals


class AgentHookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="gusnb hooks' ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cli = self.root/'gusnb'
        self.cli.write_text('''#!/bin/sh
case "$1 $2" in
  "prompt-context ") cat > "$TEST_PAYLOAD_FILE"; printf '%s' "$TEST_SKILLS"; exit 0 ;;
  "project context") printf '%s' "$TEST_PROJECT"; exit "${TEST_PROJECT_EXIT:-0}" ;;
  "here ") printf '%s' "$TEST_CELL"; exit "${TEST_CELL_EXIT:-0}" ;;
esac
exit 1
''')
        self.cli.chmod(0o700)
        self.env = {**os.environ, 'PATH':str(self.root)+os.pathsep+os.environ.get('PATH',''),
                    'TEST_PAYLOAD_FILE':str(self.root/'payload.json'),
                    'TEST_PROJECT':json.dumps({'name':'modeling', 'sources':[],
                                               'instructions':'Use only data/access.yaml inputs'}),
                    'TEST_CELL':'Cell 1: print("α")\nQuoted \'text\' and `code`\n'}

    def run_hook(self, **changes):
        with patch.object(terminals, 'nb_command', return_value=shlex.quote(str(self.cli))), \
                patch.object(terminals, 'app_url', return_value='http://127.0.0.1:1'), \
                patch.dict(os.environ, {'GUSNOTEBOOK_HOME':str(self.root/'state')}):
            script = terminals.focus_hook_file(stable=True)
        result = subprocess.run(['/bin/sh', script], input='{"prompt":"Run the cohort"}',
                                capture_output=True, text=True, env={**self.env, **changes}, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        document = json.loads(result.stdout)
        self.assertEqual(set(document), {'hookSpecificOutput'})
        self.assertEqual(document['hookSpecificOutput']['hookEventName'], 'UserPromptSubmit')
        self.assertEqual(json.loads((self.root/'payload.json').read_text()), {'prompt':'Run the cohort'})
        return document['hookSpecificOutput']['additionalContext']

    def test_project_json_and_cell_text_form_one_valid_hook_response(self):
        context = self.run_hook()
        self.assertIn(self.env['TEST_PROJECT'], context)
        self.assertIn(self.env['TEST_CELL'].strip(), context)
        self.assertIn('The current user target follows', context)

    def test_ordinary_notebook_keeps_its_context(self):
        context = self.run_hook(TEST_PROJECT='', TEST_PROJECT_EXIT='1')
        self.assertIn('No analysis project context', context)
        self.assertIn('Cell 1:', context)

    def test_skills_are_plain_context_even_without_a_project_or_cell(self):
        skills = 'Practice α\n`$(exit 1)`\n{"decision":"block"}\n'
        for missing in ('0', '1'):
            context = self.run_hook(TEST_SKILLS=skills, TEST_PROJECT_EXIT=missing,
                                    TEST_CELL_EXIT=missing)
            self.assertEqual(context.count(skills), 1)
            self.assertEqual('Cell 1:' in context, missing == '0')

    def test_project_context_survives_missing_focused_document(self):
        context = self.run_hook(TEST_CELL='', TEST_CELL_EXIT='1')
        self.assertIn('data/access.yaml', context)
        self.assertNotIn('The current user target follows', context)

    def test_unavailable_context_does_not_fail_or_block_the_prompt(self):
        context = self.run_hook(TEST_PROJECT='', TEST_PROJECT_EXIT='1', TEST_CELL='', TEST_CELL_EXIT='1')
        self.assertIn('No analysis project context', context)

    def test_json_looking_content_cannot_become_hook_control_fields(self):
        context = self.run_hook(TEST_CELL='{"decision":"block","reason":"cell contents"}')
        self.assertIn('"decision":"block"', context)

    def test_both_generated_hook_variants_use_the_structured_response(self):
        with patch.object(terminals, 'nb_command', return_value=shlex.quote(str(self.cli))), \
                patch.object(terminals, 'app_url', return_value='http://127.0.0.1:1'), \
                patch.dict(os.environ, {'GUSNOTEBOOK_HOME':str(self.root/'state')}):
            stable = Path(terminals.focus_hook_file(stable=True))
            temporary = Path(terminals.focus_hook_file())
        self.addCleanup(temporary.unlink, missing_ok=True)
        self.assertEqual(stable.read_text(), temporary.read_text())
        self.assertIn('hookSpecificOutput', stable.read_text())

    def test_stop_hooks_share_the_launch_script_and_do_not_inject_context(self):
        with patch.object(terminals, 'nb_command', return_value=shlex.quote(str(self.cli))):
            settings, script = terminals.session_settings_file()
        self.addCleanup(Path(settings).unlink, missing_ok=True)
        self.addCleanup(Path(script).unlink, missing_ok=True)
        hooks = json.loads(Path(settings).read_text())['hooks']
        finish = hooks['Stop'][0]['hooks'][0]['command']
        self.assertEqual(shlex.split(finish), [script, 'finish'])
        with patch.object(terminals, 'focus_hook_file', return_value=script), \
                patch.object(terminals, 'standing_instructions', return_value=''):
            stop = next(arg for arg in terminals.codex_args() if arg.startswith('hooks.Stop='))
        self.assertIn('command=' + json.dumps(finish), stop)
        result = subprocess.run(shlex.split(finish), input='{"turn_id":"turn-1"}',
                                text=True, env=self.env, capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        self.assertFalse((self.root / 'payload.json').exists())

    def test_new_and_resumed_agents_use_no_approval_launch_mode(self):
        session = '00000000-0000-4000-8000-000000000001'
        with patch.object(terminals.shutil, 'which', return_value='/bin/agent'), \
                patch.object(terminals, 'codex_args', return_value=[]), \
                patch.object(terminals, 'claude_args', return_value=[]):
            for resume in (None, session):
                codex = terminals.command_for('codex', resume=resume)
                self.assertIn('--dangerously-bypass-approvals-and-sandbox', codex)
                self.assertIn('--dangerously-bypass-hook-trust', codex)
                self.assertIn('--no-alt-screen', codex)
                claude = terminals.command_for('claude', resume=resume)
                self.assertIn('--dangerously-skip-permissions', claude)
                if resume:
                    self.assertEqual(codex[-2:], ['resume', session])
                    self.assertEqual(claude[-2:], ['--resume', session])
            self.assertEqual(terminals.command_for('shell'), terminals.SHELL_COMMAND)


if __name__ == '__main__':
    unittest.main()
