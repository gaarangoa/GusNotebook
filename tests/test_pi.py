"""Pi setup and history with neither a CLI nor a model server installed."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from gusnotebook import llm, pi_agent, skills, terminals
from gusnotebook.app import create_app, close_app


class PiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.state = self.root / 'state'
        self.app = create_app(dict(STATE_DIR=self.state, WORK_DIR=self.work,
                                   AUTH_TOKEN='test', START_WATCHERS=False))
        self.addCleanup(close_app, self.app)
        self.runtime = self.app.extensions['gusnotebook']
        self.client = self.app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test',
                                        HTTP_X_SESSION_ID=self.runtime.store.current().id)

    def save(self, **settings):
        return self.client.post('/api/settings', json=settings)

    def test_setup_required_before_launch_and_bad_settings_leave_last_good_config(self):
        def launch():
            return self.client.post('/api/terminals', json={'kind': 'pi'})
        self.assertEqual(launch().json['code'], 'pi_setup')
        self.assertEqual(self.save(pi_model='qwen:7b').status_code, 200)
        with patch('shutil.which', return_value=None):
            self.assertEqual(launch().json['code'], 'pi_setup')
        self.assertEqual(self.runtime.terms.list(), [])
        for invalid in [dict(pi_base_url=url) for url in (
                'file:///tmp', 'ftp://machine', 'http://user:secret@host',
                'https://host?secret', 'http://host:70000', 'http://host\n/v1')] + [
                dict(pi_context_window=0), dict(pi_model='--help'), dict(pi_model=['a']),
                dict(pi_api_key='x\ny')]:
            with self.subTest(invalid=invalid):
                self.assertEqual(self.save(**invalid).status_code, 400)
        self.assertEqual(self.client.get('/api/settings').json['settings']['pi_model'], 'qwen:7b')

    def test_key_is_per_server_in_memory_only(self):
        url = 'http://gpu.local:1234/v1'
        response = self.save(pi_api_key='test-secret', pi_base_url=url + '/', pi_model='local/coder:7b')
        self.assertEqual(response.json['settings']['pi_api_key'], llm.KEY_MASK)
        self.assertEqual(response.json['settings']['pi_base_url'], url)
        self.assertNotIn('test-secret', (self.state / 'settings.json').read_text())
        self.save(pi_api_key=llm.KEY_MASK)
        with patch.object(pi_agent, 'list_models', return_value=['local/coder:7b']) as lookup:
            for host, expected in [(url, 'test-secret'), ('http://elsewhere/v1', '')]:
                result = self.client.post('/api/pi/models', json={'pi_base_url': host, 'pi_api_key': llm.KEY_MASK})
                self.assertEqual(result.json['models'], ['local/coder:7b'])
                lookup.assert_called_with(host, expected)
        self.assertEqual(self.save(pi_base_url='http://other/v1').json['settings']['pi_api_key'], '')

    @patch.object(terminals.Session, 'start', lambda session: session)
    @patch('shutil.which', return_value='/fake/pi')
    def test_launch_hook_and_native_history(self, _):
        self.save(pi_model='library/qwen:7b', claude_instructions='Keep a change log.')
        session_id = str(uuid4())
        path = self.state / 'pi' / 'sessions' / '--work--' / f'time_{session_id}.jsonl'
        path.parent.mkdir(parents=True)
        entries = [
            dict(type='session', id=session_id, cwd=str(self.work)),
            dict(type='message', id='a', message=dict(role='system', content='hidden')),
            dict(type='message', id='b', message=dict(role='user', content='Check this')),
            dict(type='message', id='c', message=dict(role='assistant', content=[
                dict(type='thinking', thinking='private'), dict(type='text', text='Checked')])),
        ]
        path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
        body = dict(folder=str(self.work), provider='pi', id=session_id)
        preview = self.client.get('/api/agent-sessions/preview', query_string=body).json
        self.assertEqual([m['text'] for m in preview['messages']], ['Check this', 'Checked'])
        renamed = self.client.patch('/api/agent-sessions', json={**body, 'title': 'Review'})
        self.assertEqual(renamed.json['title'], 'Review')
        self.assertEqual(json.loads(path.read_text().splitlines()[-1])['parentId'], 'c')

        response = self.client.post('/api/terminals', json=dict(kind='pi', cwd=str(self.work), resume=session_id))
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['kind'], 'pi')
        terminal = self.runtime.terms.get(response.json['id'])
        command = terminal.command
        self.assertEqual(command[command.index('--session')+1], session_id)
        self.assertEqual(command[command.index('--model')+1], 'library/qwen:7b')
        self.assertEqual(command[command.index('--agent-dir')+1], str(self.state / 'pi'))
        self.assertIn('--offline', command)
        self.assertIn('--no-mcp', command)
        self.assertIn('Keep a change log.', Path(command[command.index('--append-system-prompt')+1]).read_text())
        self.assertTrue(Path(command[command.index('--extension')+1]).is_file())
        with self.app.app_context():
            skills.save('Short rule', '', 'Show units in tables.')
            full = skills.prompt_context(['d3-visualization', 'short-rule'])
        with patch.object(self.runtime.store.current(), 'enabled_skills', ['d3-visualization', 'short-rule']):
            result = self.client.post('/api/prompt', json=dict(prompt='Review', session_id=session_id),
                                      headers={'X-Terminal-Id': terminal.id})
        context = result.json['skill_context']
        self.assertIn('Show units in tables.', context)
        self.assertIn('d3-visualization/SKILL.md', context)
        self.assertLess(len(context), len(full))
        self.assertNotIn('html-slide-deck', context)
        self.runtime.terms.close(terminal.id)
        self.assertEqual(self.client.delete('/api/agent-sessions', json=body).status_code, 200)
        self.assertFalse(path.exists())
