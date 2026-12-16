"""Native-history discovery, bounded previews, and explicit resume routing."""

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from gusnotebook.agent_sessions import AgentSessions, CodexHistory, ClaudeHistory, WINDOW
from gusnotebook.app import create_app, close_app
from gusnotebook import terminals


def write_session(root, provider, cwd, title='Analyse the data', session_id=None, source='cli'):
    session_id = session_id or str(uuid4())
    if provider == 'codex':
        path = root / 'sessions' / '2026' / '11' / '26' / f'rollout-{session_id}.jsonl'
        records = [dict(type='session_meta', payload=dict(id=session_id, cwd=str(cwd), source=source)),
                   dict(type='response_item', payload=dict(type='message', role='user', content=[dict(type='input_text', text=title)])),
                   dict(type='response_item', payload=dict(type='message', role='assistant', content=[dict(type='output_text', text='Here are the results.')]))]
    else:
        path = root / 'projects' / 'encoded-project' / (session_id + '.jsonl')
        records = [dict(type='user', sessionId=session_id, cwd=str(cwd), message=dict(role='user', content=title)),
                   dict(type='assistant', message=dict(role='assistant', content=[dict(type='text', text='Here are the results.')]))]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(r) + '\n' for r in records))
    return session_id, path


class SessionFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root / 'work'
        self.work.mkdir()
        self.codex = self.root / 'codex'
        self.claude = self.root / 'claude'
        self.state = self.root / 'bindings.json'
        self.providers = [CodexHistory(self.codex), ClaudeHistory(self.claude)]
        self.manager = AgentSessions(self.state, self.providers)


class AgentSessionTests(SessionFixture):
    def test_both_providers_exact_folder_children_and_symlink_alias(self):
        nested = self.work / 'nested'
        nested.mkdir()
        sibling = self.root / 'work-other'
        sibling.mkdir()
        a, _ = write_session(self.codex, 'codex', self.work)
        b, _ = write_session(self.claude, 'claude', self.work)
        c, _ = write_session(self.codex, 'codex', nested)
        write_session(self.claude, 'claude', sibling)
        write_session(self.codex, 'codex', self.work, source={'subagent': {'spawn': {}}})
        alias = self.root / 'alias'
        alias.symlink_to(self.work, target_is_directory=True)
        self.assertEqual({r['id'] for r in self.manager.catalog(alias)['sessions']}, {a, b})
        self.assertEqual({r['id'] for r in self.manager.catalog(self.work, True)['sessions']}, {a, b, c})

    def test_sqlite_index_and_older_rollouts_coexist_and_rename_is_used(self):
        sid, path = write_session(self.codex, 'codex', self.work)
        second, _ = write_session(self.codex, 'codex', self.work, 'Older CLI')
        with sqlite3.connect(self.codex / 'state_5.sqlite') as conn:
            conn.execute('create table threads (id text, cwd text, title text, rollout_path text, updated_at integer, archived integer)')
            conn.execute('insert into threads values (?, ?, ?, ?, ?, 0)', (sid, str(self.work), 'Indexed title', str(path), 12))
        (self.codex / 'session_index.jsonl').write_text(json.dumps(dict(id=sid, thread_name='Renamed conversation')) + '\n')
        rows = self.manager.catalog(self.work)['sessions']
        self.assertEqual({r['id'] for r in rows}, {sid, second})
        self.assertEqual(next(r for r in rows if r['id'] == sid)['title'], 'Renamed conversation')
        (self.codex / 'state_5.sqlite').write_bytes(b'not a database')
        self.assertEqual(len(self.manager.catalog(self.work)['sessions']), 2)

    def test_large_preview_is_bounded_and_omits_tools_and_hidden_thinking(self):
        sid, path = write_session(self.codex, 'codex', self.work)
        with path.open('a') as stream:
            stream.write(json.dumps(dict(type='response_item', payload=dict(type='function_call_output', output='x' * (WINDOW * 3)))) + '\n')
            stream.write('malformed json\n')
            stream.write(json.dumps(dict(type='response_item', payload=['malformed'])) + '\n')
            stream.write(json.dumps(dict(type='response_item', payload=dict(type='message', role='assistant', channel='analysis', content='private reasoning'))) + '\n')
            stream.write(json.dumps(dict(type='response_item', payload=dict(type='message', role='user', content='<turn_aborted>interrupted</turn_aborted>'))) + '\n')
            stream.write(json.dumps(dict(type='response_item', payload=dict(type='message', role='assistant', content='Visible answer'))) + '\n')
        row = self.manager.find(self.work, 'codex', sid)
        preview = self.manager.preview(row)
        self.assertTrue(preview['truncated'])
        self.assertEqual([m['text'] for m in preview['messages']], ['Visible answer'])
        self.assertLess(len(json.dumps(preview)), WINDOW)

    def test_live_actions_only_cover_current_turn_and_never_change_native_history(self):
        sid, path = write_session(self.codex, 'codex', self.work)
        chat = terminals.LiveChat()
        with patch('gusnotebook.agent_sessions.time.time', return_value=100):
            chat.start(sid, 'first', 'Review changes')
        calls = [
            dict(type='function_call', name='exec_command', arguments=json.dumps(dict(cmd='rg secret'))),
            dict(type='function_call', name='exec_command', arguments=json.dumps(dict(cmd='git diff -- secret'))),
            dict(type='function_call', name='exec_command', arguments=json.dumps(dict(cmd='pytest -q secret'))),
            dict(type='function_call_output', output='secret'),
            dict(type='reasoning', summary='secret'),
            dict(type='custom_tool_call', name='apply_patch', input='secret'),
            dict(type='web_search_call', action=dict(query='secret')),
            dict(type='function_call', name='secret', arguments='malformed')]
        with path.open('a') as stream:
            for call in calls:
                stream.write(json.dumps(dict(type='response_item', timestamp=101, payload=call)) + '\n')
        content = path.read_bytes()
        with patch('gusnotebook.agent_sessions.time.time', return_value=104):
            active = chat.read(self.manager, 'codex')
        self.assertEqual(active['elapsed'], 4)
        self.assertEqual(active['actions'], ['Checking Git', 'Running tests', 'Editing files',
                                             'Checking the web', 'Using a tool'])
        self.assertNotIn('secret', json.dumps(active))
        self.assertNotIn('Running tests', json.dumps(active['messages']))
        chat.finish('first', 'Done')
        finished = chat.read(self.manager, 'codex', active['version'])
        self.assertNotIn('actions', finished)
        self.assertNotIn('elapsed', finished)
        self.assertNotIn('actions', self.manager.preview(dict(provider='codex', _path=path)))
        chat.start(sid, 'second', 'Review changes')
        self.assertEqual(chat.read(self.manager, 'codex')['actions'], [])
        self.assertEqual(path.read_bytes(), content)

    def test_live_claude_and_pi_actions_only_include_safe_file_names(self):
        path = self.root / 'tools.jsonl'
        for provider, kind, block in [('pi', 'message', 'toolCall'), ('claude', 'assistant', 'tool_use')]:
            with self.subTest(provider=provider):
                args = {'arguments': dict(path='/secret/index.html')} if provider == 'pi' else {
                    'input': dict(file_path='/secret/index.html')}
                content = [dict(type='thinking', thinking='secret'), dict(type=block, name='Read', **args),
                           dict(type=block, name='Edit', input=dict(path='secret\ntext'))]
                call = dict(type=kind, timestamp='2026-12-16T12:00:00Z', message=dict(role='assistant', content=content))
                path.write_text(''.join(json.dumps(row) + '\n' for row in
                                        [dict(call, timestamp=1), dict(call, isSidechain=True), call]))
                active = self.manager.preview(dict(provider=provider, _path=path), active_since=100)
                self.assertEqual(active['actions'], ['Reading index.html', 'Editing a file'])
                self.assertEqual(active['messages'], [])
                self.assertNotIn('secret', json.dumps(active))

    def test_claude_custom_title_and_only_text_messages(self):
        sid, path = write_session(self.claude, 'claude', self.work)
        with path.open('a') as stream:
            for row in [dict(type='custom-title', customTitle='Final analysis'),
                        dict(type='assistant', message=dict(role='assistant', content=[dict(type='thinking', thinking='hidden'), dict(type='text', text='Visible')])),
                        dict(type='user', message=dict(role='user', content=[dict(type='tool_result', content='tool output')]))]:
                stream.write(json.dumps(row) + '\n')
        row = self.manager.find(self.work, 'claude', sid)
        self.assertEqual(row['title'], 'Final analysis')
        self.assertEqual([m['text'] for m in self.manager.preview(row)['messages']], ['Analyse the data', 'Here are the results.', 'Visible'])

    def test_bindings_survive_restart_and_bad_ids_cannot_select_files(self):
        sid, _ = write_session(self.codex, 'codex', self.work)
        self.manager.remember('codex', sid, 'project-explicit')
        reopened = AgentSessions(self.state, self.providers)
        self.assertEqual(reopened.find(self.work, 'codex', sid)['project'], 'project-explicit')
        for value in ['--help', '../secrets', '$(echo broken)', str(uuid4())]:
            with self.assertRaises(ValueError):
                reopened.find(self.work, 'codex', value)
        with self.assertRaises(ValueError):
            reopened.find(self.root, 'codex', sid)


class AgentSessionRouteTests(SessionFixture):
    def setUp(self):
        super().setUp()
        self.app = create_app(dict(STATE_DIR=str(self.root/'state'), WORK_DIR=str(self.work),
                                  START_WATCHERS=False, AUTH_TOKEN='test'))
        self.addCleanup(close_app, self.app)
        self.runtime = self.app.extensions['gusnotebook']
        self.runtime.agent_sessions = self.manager
        self.workspace = self.runtime.store.current()
        self.client = self.app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_SESSION_ID=self.workspace.id)

    def test_folder_range_and_relative_labels(self):
        project = self.work / 'team' / 'project'
        project.mkdir(parents=True)
        alias = self.root / 'alias'
        alias.symlink_to(project, target_is_directory=True)
        for provider, cwd in [('codex', project), ('claude', project.parent), ('codex', self.work),
                              ('claude', project / 'notes'), ('claude', project.parent / 'other'),
                              ('codex', self.work / 'other'), ('claude', self.root),
                              ('claude', self.work.with_name('work-old'))]:
            write_session(self.codex if provider == 'codex' else self.claude, provider, cwd)

        def catalog(**filters):
            return self.client.get('/api/agent-sessions', query_string={'folder': str(alias), **filters})

        for filters, expected in [
            ({}, {'.'}),
            ({'levels_up': 1}, {'.', '..'}),
            ({'levels_up': 2}, {'.', '..', '../..'}),
            ({'levels_up': 0, 'children': 1}, {'.', 'notes'}),
            ({'levels_up': 1, 'children': 1}, {'.', '..', 'notes', '../other'}),
            ({'levels_up': 2, 'children': 1}, {'.', '..', '../..', 'notes', '../other', '../../other'}),
            ({'levels_up': 2, 'children': 1, 'q': 'other', 'provider': 'codex'}, {'../../other'}),
            ({'levels_up': 2, 'children': 1, 'q': '../../other'}, {'../../other'}),
        ]:
            with self.subTest(filters=filters):
                response = catalog(**filters)
                self.assertEqual(response.status_code, 200, response.json)
                self.assertEqual({row['relative_folder'] for row in response.json['sessions']}, expected)
        for invalid in (-1, 3, 'two'):
            self.assertEqual(catalog(levels_up=invalid).status_code, 400)

    def test_tree_counts_include_folders_beyond_first_page_and_selected_folder_filters(self):
        sibling = self.root / 'sibling'
        nested = sibling / 'notes'
        for cwd in (sibling, nested, self.work, self.work):
            write_session(self.claude, 'claude', cwd, cwd.name)
        params = dict(folder=str(self.work), tree=1, levels_up=1)
        def listing(**changes):
            return self.client.get('/api/agent-sessions', query_string={**params, **changes}).json
        with patch('gusnotebook.agent_session_routes.PAGE_SIZE', 1):
            overview = listing()
            self.assertEqual(overview['folders'], {str(self.work): 2, str(sibling): 1, str(nested): 1})
            self.assertEqual(overview['total'], 2)
            self.assertEqual(len(overview['sessions']), 1)
            exact = listing(in_folder=str(sibling))
            self.assertEqual(exact['total'], 1)
            self.assertEqual(exact['sessions'][0]['cwd'], str(sibling))
            self.assertEqual(listing(in_folder=str(sibling), children=1)['total'], 2)
            filtered = listing(in_folder=str(sibling), q='missing')
            self.assertEqual(filtered['total'], 0)
            self.assertEqual(filtered['folders'], overview['folders'])
            narrow = listing(levels_up=0, in_folder=str(sibling))
            self.assertEqual(narrow['total'], 0)
            self.assertEqual(narrow['folders'], {str(self.work): 2})

    def test_subfolder_depth_before_pagination_and_filtered_counts(self):
        branch = self.work / 'branch'
        leaf = branch / 'child' / 'leaf'
        for cwd in (branch, branch / 'child', leaf, leaf / 'notes', self.work / 'branch-other'):
            write_session(self.codex, 'codex', cwd, 'Report')
        write_session(self.claude, 'claude', leaf, 'Review')
        params = dict(folder=str(self.work), in_folder=str(branch), tree=1)
        def listing(depth, **extra):
            return self.client.get('/api/agent-sessions', query_string={**params, 'depth': depth, **extra})
        with patch('gusnotebook.agent_session_routes.PAGE_SIZE', 1):
            for depth, expected in [(0, 1), (1, 2), (2, 4), ('all', 5)]:
                with self.subTest(depth=depth):
                    page = listing(depth).json
                    self.assertEqual(page['total'], expected)
                    self.assertEqual(len(page['sessions']), 1)
                    self.assertEqual(page['next_offset'], 1 if expected > 1 else None)
            page = listing(2, provider='claude', q='review').json
            self.assertEqual(page['total'], 1)
            self.assertEqual(page['folders'][str(leaf)], 1)
            self.assertEqual(page['folders'][str(branch)], 0)
            self.assertEqual(page['sessions'][0]['cwd'], str(leaf))
        for invalid in (-1, 'many'):
            self.assertEqual(listing(invalid).status_code, 400)

    def test_api_filters_paginates_and_never_returns_storage_paths(self):
        for n in range(103):
            write_session(self.codex, 'codex', self.work, f'Analysis {n}')
        write_session(self.claude, 'claude', self.work, 'Special Claude title')
        data = self.client.get('/api/agent-sessions', query_string={'folder':str(self.work)}).json
        self.assertEqual(data['total'], 104)
        self.assertEqual(len(data['sessions']), 100)
        self.assertEqual(data['next_offset'], 100)
        self.assertNotIn('_path', json.dumps(data))
        filtered = self.client.get('/api/agent-sessions', query_string={'folder':str(self.work), 'provider':'claude', 'q':'special'}).json
        self.assertEqual(filtered['total'], 1)
        row = filtered['sessions'][0]
        preview = self.client.get('/api/agent-sessions/preview', query_string={'folder':str(self.work), 'provider':'claude', 'id':row['id']})
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(len(preview.json['messages']), 2)
        self.assertEqual(self.app.test_client().get('/api/agent-sessions').status_code, 401)

    def launch(self, provider, sid, cwd=None):
        return self.client.post('/api/terminals', json=dict(kind=provider, cwd=str(cwd or self.work), resume=sid))

    @patch('gusnotebook.terminals.Session.start', lambda s: (setattr(s, 'alive', True) or s))
    @patch('gusnotebook.terminals.codex_args', return_value=[])
    @patch('gusnotebook.terminals.shutil.which', return_value='/fake/cli')
    def test_chat_uses_attached_history_without_leaking_or_repeating_late_replies(self, which, args):
        sid, path = write_session(self.codex, 'codex', self.work)
        terminal = self.launch('codex', sid).json['id']
        url = '/api/terminals/' + terminal + '/chat'
        snapshot = self.client.get(url).json
        self.assertEqual([m['role'] for m in snapshot['messages']], ['user', 'assistant'])
        self.assertNotIn(str(path), json.dumps(snapshot))
        self.assertEqual(self.client.get(url, query_string={'since': snapshot['version']}).json, {'unchanged': True})
        other = self.runtime.store.create('Other', str(self.work), switch=False)
        self.assertEqual(self.client.get(url, headers={'X-Session-Id': other.id}).status_code, 404)
        self.assertEqual(self.client.get(url, headers={'X-Session-Id': 'stale'}).status_code, 404)
        self.assertEqual(self.app.test_client().get(url).status_code, 401)
        shell = self.client.post('/api/terminals', json={'kind': 'shell'}).json['id']
        self.assertEqual(self.client.get('/api/terminals/' + shell + '/chat').status_code, 404)
        headers = {'X-Terminal-Id': terminal}
        self.assertEqual(self.client.post(url, headers=headers, json={'text': 'wrong agent'}).status_code, 403)
        self.client.post('/api/prompt', headers=headers, json=dict(session_id=sid, turn_id='new', prompt='Question'))
        self.client.post('/api/prompt', headers=headers, json=dict(finished=True, turn_id='old', answer='Wrong reply'))
        self.assertTrue(self.client.get(url).json['working'])
        self.client.post('/api/prompt', headers=headers, json=dict(finished=True, turn_id='new', answer='Answer'))
        for written in (False, True):
            if written:
                with path.open('a') as log:
                    for role, text in [('user', 'Question'), ('assistant', 'Answer')]:
                        row = dict(type='response_item', payload=dict(type='message', role=role, content=text))
                        log.write(json.dumps(row) + '\n')
            data = self.client.get(url).json
            self.assertFalse(data['working'])
            self.assertEqual([m['text'] for m in data['messages']],
                             ['Analyse the data', 'Here are the results.', 'Question', 'Answer'])

    def test_live_text_is_transient_and_ignores_late_updates(self):
        chat = terminals.LiveChat()
        chat.start(None, 'turn', 'Prompt')
        self.assertFalse(chat.update('other', 'Stale'))
        version = chat.read(self.manager, 'pi')['version']
        for text in ['Start', 'Start of a reply']:
            self.assertTrue(chat.update('turn', text))
            delta = chat.read(self.manager, 'pi', version)
            self.assertNotIn('messages', delta)
            self.assertEqual(delta['partial'], text)
            version = delta['version']
            result = chat.read(self.manager, 'pi')
            self.assertEqual([m['text'] for m in result['messages']], ['Prompt', text])
            self.assertTrue(result['messages'][-1]['streaming'])
        chat.finish('turn', 'Final answer')
        self.assertFalse(chat.update('turn', 'Duplicate'))
        self.assertEqual([m['text'] for m in chat.read(self.manager, 'pi')['messages']], ['Prompt', 'Final answer'])

    @patch('gusnotebook.terminals.Session.start', lambda s: (setattr(s, 'alive', True) or s))
    @patch('gusnotebook.terminals.claude_args', return_value=[])
    @patch('gusnotebook.terminals.shutil.which', return_value='/fake/cli')
    def test_claude_readiness_is_scoped_and_survives_reattachment(self, which, args):
        info = self.launch('claude', None).json
        self.assertFalse(info['agent_ready'])
        headers = {'X-Terminal-Id': info['id']}
        other = self.runtime.store.create('Other', str(self.work), switch=False)
        wrong = {**headers, 'X-Session-Id': other.id}
        self.assertEqual(self.client.post('/api/prompt', headers=wrong, json={'ready': True}).status_code, 400)
        url = '/api/terminals?session=mine'
        self.assertFalse(self.client.get(url).json['terminals'][0]['agent_ready'])
        self.assertEqual(self.client.post('/api/prompt', headers=headers, json={'ready': True}).status_code, 200)
        self.assertTrue(self.client.get(url).json['terminals'][0]['agent_ready'])

    @patch('gusnotebook.terminals.Session.start', lambda s: (setattr(s, 'alive', True) or s))
    @patch('gusnotebook.terminals.codex_args', return_value=['-c', 'test=true'])
    @patch('gusnotebook.terminals.shutil.which', return_value='/fake/cli')
    def test_resume_uses_exact_id_and_reuses_live_terminal(self, which, args):
        sid, _ = write_session(self.codex, 'codex', self.work)
        response = self.launch('codex', sid)
        self.assertEqual(response.status_code, 200, response.json)
        terminal = self.runtime.terms.get(response.json['id'])
        self.assertEqual(terminal.command[-2:], ['resume', sid])
        self.assertIsNone(terminal.project)
        self.assertEqual(self.launch('codex', sid).json['id'], terminal.id)
        self.assertEqual(len(self.runtime.terms.list()), 1)
        self.assertEqual(self.launch('codex', '../secrets').status_code, 400)
        self.assertEqual(self.launch('claude', sid).status_code, 400)

    @patch('gusnotebook.terminals.Session.start', lambda s: (setattr(s, 'alive', True) or s))
    @patch('gusnotebook.terminals.codex_args', return_value=['-c', 'test=true'])
    @patch('gusnotebook.terminals.shutil.which', return_value='/fake/cli')
    def test_resume_in_another_workspace_requires_current_confirmation(self, which, args):
        sid, path = write_session(self.codex, 'codex', self.work)
        other_id, _ = write_session(self.codex, 'codex', self.work)
        original = self.launch('codex', sid).json['id']
        unrelated = self.launch('codex', other_id).json['id']
        target = self.runtime.store.create('Analysis', str(self.work), switch=False)
        target.instructions = 'Use this workspace'

        def resume(**extra):
            return self.client.post('/api/terminals', headers={'X-Session-Id': target.id},
                                    json=dict(kind='codex', cwd=str(self.work), resume=sid, **extra))

        conflict = resume()
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json['code'], 'conversation_open_elsewhere')
        self.assertEqual(conflict.json['source_name'], self.workspace.name)
        self.assertEqual(conflict.json['destination_name'], target.name)
        confirmation = conflict.json['replace_terminal']
        self.assertEqual(confirmation['terminal'], original)
        self.assertEqual(resume(replace_terminal=dict(confirmation, terminal=unrelated)).status_code, 409)
        self.assertEqual(resume(replace_terminal=confirmation, project='missing').status_code, 400)
        self.assertTrue(self.runtime.terms.get(original).alive)
        self.assertEqual(target.terminals, [])

        # A different window closed and reopened the conversation while the
        # confirmation was on screen. The old prompt cannot close its successor.
        self.client.delete('/api/terminals/' + original)
        replacement = self.launch('codex', sid).json['id']
        self.assertEqual(resume(replace_terminal=confirmation).status_code, 409)
        self.assertTrue(self.runtime.terms.get(replacement).alive)
        confirmed = resume(replace_terminal=resume().json['replace_terminal'])
        self.assertEqual(confirmed.status_code, 200, confirmed.json)
        args.assert_called_with(target.instructions)
        self.assertEqual(confirmed.json['workspace'], target.id)
        self.assertEqual(confirmed.json['agent_session'], sid)
        self.assertEqual(target.terminals, [confirmed.json['id']])
        self.assertEqual(self.workspace.terminals, [unrelated])
        self.assertTrue(self.runtime.terms.get(unrelated).alive)
        self.assertIsNone(self.runtime.terms.get(replacement))
        self.assertTrue(path.exists())

    @patch('gusnotebook.terminals.Session.start', lambda s: (setattr(s, 'alive', True) or s))
    @patch('gusnotebook.terminals.claude_args', side_effect=lambda instructions, restrictions: ['--injected', instructions or ''])
    @patch('gusnotebook.terminals.shutil.which', return_value='/fake/cli')
    def test_resume_infers_project_from_saved_directory_and_survives_hook(self, which, args):
        project = self.client.post('/api/projects', json=dict(name='linked', location=str(self.work))).json
        sid, _ = write_session(self.claude, 'claude', project['path'])
        # The saved directory supplies context even for sessions created elsewhere.
        ordinary = self.launch('claude', sid, project['path']).json
        self.assertEqual(ordinary['project'], project['id'])
        self.runtime.terms.close(ordinary['id'])
        self.manager.remember('claude', sid, project['id'])
        linked = self.launch('claude', sid, project['path']).json
        self.assertEqual(linked['project'], project['id'])
        terminal = self.runtime.terms.get(linked['id'])
        self.assertEqual(terminal.command[-2:], ['--resume', sid])
        self.assertNotIn('data/access.yaml', terminal.command[3])
        self.assertEqual(self.client.get('/api/projects/context?brief=1', headers={
            'X-Terminal-Id': terminal.id}).json['name'], 'linked')
        self.assertNotIn('html-slide-deck', terminal.command[3])
        new_id = str(uuid4())
        response = self.client.post('/api/prompt', json=dict(session_id=new_id), headers={'X-Terminal-Id':terminal.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(terminal.agent_session, new_id)
        self.assertEqual(AgentSessions(self.state, self.providers).bindings['claude:' + new_id], project['id'])
        switched = self.client.post('/api/projects', json=dict(name='next', location=str(self.work)),
                                    headers={'X-Terminal-Id':terminal.id}).json
        self.assertEqual(AgentSessions(self.state, self.providers).bindings['claude:' + new_id], switched['id'])

    @patch('gusnotebook.terminals.shutil.which', return_value=None)
    def test_missing_cli_keeps_preview_but_cannot_resume(self, which):
        sid, _ = write_session(self.claude, 'claude', self.work)
        self.assertFalse(self.manager.find(self.work, 'claude', sid)['available'])
        self.assertEqual(self.launch('claude', sid).status_code, 400)


if __name__ == '__main__':
    unittest.main()
