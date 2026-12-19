"""Per-document agent input rules, with isolated sessions and no real providers."""

from collections import deque
from datetime import datetime, timezone
import io
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gusnotebook import cli, document_data
from gusnotebook.app import close_app, create_app
from gusnotebook.sessions import SessionStore


class DocumentDataTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = create_app(dict(STATE_DIR=self.root / 'state', WORK_DIR=self.root, AUTH_TOKEN='test',
                                   START_WATCHERS=False, TESTING=True))
        self.addCleanup(close_app, self.app)
        self.state = self.app.extensions['gusnotebook']
        self.session = self.state.store.current()
        self.http = self.app.test_client()
        self.http.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_SESSION_ID=self.session.id)
        self.browser = {'X-Client-Id': 'browser'}
        self.term = SimpleNamespace(id='t1', kind='claude', workspace=self.session.id, cwd=str(self.root),
                                    project=None, chat=None, alive=True, pending_documents=deque(), _lock=threading.Lock())
        lookup = patch.object(self.state.terms, 'get', side_effect=lambda tid: self.term if tid == 't1' else None)
        lookup.start()
        self.addCleanup(lookup.stop)
        self.agent = {'X-Terminal-Id': self.term.id}
        self.nb = str(self.root / 'analysis.ipynb')
        self.html = str(self.root / 'report.html')
        Path(self.html).write_text('<h1>Study</h1>')
        for path in [self.html, self.nb]:
            response = self.http.post('/api/open', json=dict(path=path))
            self.assertEqual(response.status_code, 200, response.json)
        source = self.root / 'catalog'
        (source / 'raw').mkdir(parents=True)
        self.data = str(source / 'samples.csv')
        self.private = str(source / 'private.csv')
        self.raw = str(source / 'raw')
        self.extra = str(self.root / 'extra.tsv')
        for path in [self.data, self.private, self.extra, Path(self.raw) / 'values.csv']:
            Path(path).write_text('id,value\nA,SENSITIVE_RECORD\n')
        self.key = self.http.post('/api/data/sources', headers=self.browser,
                                  json=dict(action='add', path=str(source), writable=True)).json['id']
        self.selection = [dict(path=self.data, folder=False, source=self.key),
                          dict(path=self.raw, folder=True, source=self.key), dict(path=self.extra, folder=False)]

    def save(self, inputs, document=None, status=200):
        r = self.http.post('/api/data/document', query_string=dict(path=document or self.nb),
                           headers=self.browser, json=dict(inputs=inputs))
        self.assertEqual(r.status_code, status, r.json)
        return r.json

    def prompt(self, prompt='Summarize', **extra):
        r = self.http.post('/api/prompt', headers=self.agent, json=dict(prompt=prompt, **extra))
        self.assertEqual(r.status_code, 200, r.json)
        return r.json.get('data_context', '')

    def get(self, endpoint, **query):
        return self.http.get('/api/' + endpoint, query_string=query, headers=self.agent)

    def test_persistence_is_per_session_and_document(self):
        self.assertEqual(self.save(self.selection)['inputs'], self.selection)
        self.save(self.selection[1:2], self.html)
        self.state.store.drop_tab(self.nb, self.session.id)
        moved = str(self.root / 'renamed.ipynb')
        self.state.store.rename_tab(self.nb, moved)
        other = self.state.store.create('Other', self.root)
        self.state.store.add_tab(moved, other.id)
        store = SessionStore(self.state.store.path)
        self.assertEqual(store.get(self.session.id).document_data, {moved:self.selection, self.html:self.selection[1:2]})
        self.assertFalse(store.get(other.id).document_data)
        self.assertNotIn('document_data', self.session.to_json())
        self.assertNotIn(self.extra, Path(self.nb).read_text())
        self.assertEqual(len(self.state.data_catalog.sources()), 1)

    def test_live_hooks_and_queued_message_target(self):
        self.assertEqual(self.prompt(), '')
        self.save(self.selection[:1])
        self.save(self.selection[2:], self.html)
        for kind in ('codex', 'claude', 'pi'):
            self.term.kind = kind
            hint = self.http.post('/api/prompt', headers=self.agent, json=dict(prompt='Plan')).json['layout_context']
            self.assertIn('gusnb data output', hint)
            self.assertIn(self.session.root, hint)
            self.assertNotIn('SENSITIVE_RECORD', hint)
            document_data.queue_message(self.session, self.term, self.nb, 'Summarize')
            self.state.store.set_active(self.session.id, self.html)
            context = self.prompt(turn_id='first')
            self.assertIn(self.data, context)
            self.assertNotIn('SENSITIVE_RECORD', context)
            self.assertNotIn(self.extra, context)
            self.prompt(finished=True, turn_id='old')
            self.assertEqual(self.get('data/allowed').json['inputs'], self.selection[:1])
            self.prompt(finished=True, turn_id='first')
            self.assertIn(self.extra, self.prompt())
            self.assertEqual(self.get('data/allowed').json['inputs'], self.selection[2:])
        self.save([], self.html)
        self.assertIn('Discard previous', self.prompt())
        self.assertEqual(self.prompt(), '')
        self.assertEqual(self.get('data/sources').json['sources'][0]['id'], self.key)

    def test_single_file_does_not_grant_its_siblings(self):
        self.save(self.selection)
        self.prompt()
        self.assertEqual(len(self.get('data/list').json['items']), 3)
        self.assertFalse(self.get('data/list', q='private').json['items'])
        self.assertEqual(self.get('data/list', q='values').json['items'][0]['name'], 'values.csv')
        for path in [self.extra, self.data, self.raw + '/values.csv']:
            r = self.get('data/info', path=path)
            self.assertEqual(r.status_code, 200, r.json)
            self.assertEqual(r.json['absolute'], path)
        for path in (self.private, self.raw + '/../private.csv', self.raw + '2/file'):
            self.assertGreaterEqual(self.get('data/info', path=path).status_code, 400)
        self.assertEqual(self.get('data/list', source='selected-0').status_code, 403)
        self.assertEqual(self.get('files', path=str(Path(self.data).parent)).status_code, 403)
        self.assertEqual(self.get('files', path=self.raw).status_code, 200)
        link = Path(self.raw) / 'escape'
        link.symlink_to(self.private)
        self.assertEqual(self.get('files/download', path=str(link)).status_code, 403)
        self.assertGreaterEqual(self.get('data/info', path=str(link)).status_code, 400)
        self.assertEqual(self.http.post('/api/open', json=dict(path=self.private), headers=self.agent).status_code, 403)
        self.assertEqual(self.http.post('/api/open', headers=self.browser, json=dict(path=self.private)).status_code, 200)
        for name in ('document', 'register', 'transfer', 'save'):
            self.assertEqual(self.http.post('/api/data/' + name, headers=self.agent, json={}).status_code, 403)
        r = self.http.post('/api/data/insert', headers=self.agent, json=dict(path=self.data))
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(r.json['notebook'], self.nb)
        self.assertIn(self.data, Path(self.nb).read_text())
        self.assertEqual(self.http.get('/api/data/info', query_string=dict(path=self.private),
                                       headers=self.browser).status_code, 200)

    def test_inline_ai_uses_the_named_document(self):
        self.save(self.selection[:1])
        cell = self.state.notebooks.get(self.nb).add_cell(source='load')
        self.state.store.set_active(self.session.id, self.html)
        with patch('gusnotebook.llm.generate', return_value=dict(code='x = 1')) as generate:
            result = self.http.post('/api/cells/' + cell['id'] + '/ai', json=dict(notebook=self.nb, prompt='load'))
            self.assertEqual(result.status_code, 200, result.json)
            self.assertIn(self.data, generate.call_args.kwargs['data_context'])

    def test_validate_and_bound_context(self):
        self.save(self.selection)
        self.save([dict(path=self.extra, source=self.key, folder=False)], status=400)
        self.save([dict(path='../catalog', folder=True)], status=400)
        self.save([dict(path=self.extra, folder=True)], status=400)
        self.save([], str(self.root / 'closed.html'), status=400)
        self.assertEqual(self.session.document_data[self.nb], self.selection)
        rows = [dict(path='/' + 'large' * 45 + str(i), folder=False) for i in range(100)]
        self.state.store.set_document_data(self.session.id, self.nb, rows)
        rule = self.prompt()
        self.assertIn('gusnb data allowed', rule)
        self.assertLess(len(rule), 700)
        self.assertEqual(self.get('data/allowed', offset=20).json['inputs'], rows[20:40])
        with patch('sys.stdin', io.StringIO('{"prompt":"test"}')), patch('sys.stdout', new_callable=io.StringIO) as out, \
                patch.object(cli, 'call', return_value=dict(data_context=rule, skill_context='x' * 5000)):
            cli.cmd_prompt_context(SimpleNamespace(finished=False))
            self.assertIn(rule, out.getvalue())

    def test_project_intersection(self):
        scope = document_data.Scope(self.nb, self.selection)
        narrowed = scope.intersect(dict(files=[self.private], directories=[str(Path(self.data).parent)]))
        self.assertEqual(narrowed, dict(files=[self.data], directories=[self.raw]))

    @patch('boto3.Session')
    def test_registered_bucket(self, sdk):
        aws = sdk.return_value.client.return_value
        aws.head_object.return_value = dict(LastModified=datetime.now(timezone.utc), ETag='"etag"', ContentLength=5)
        uri = 's3://research-data/study'
        r = self.http.post('/api/data/sources', headers=self.browser, json=dict(action='add', kind='s3', path=uri))
        key = r.json['id']
        selected = dict(path=uri + '/file.tsv', source=key, folder=False)
        self.save([dict(selected, source='other')], status=400)
        self.save([selected])
        self.assertIn(selected['path'], self.prompt())
        self.assertEqual(self.get('data/info', path=selected['path']).json['absolute'], selected['path'])
        self.assertEqual(self.get('data/info', path=uri + '/other.tsv').status_code, 400)
        inserted = self.http.post('/api/data/insert', headers=self.agent, json=dict(path=selected['path']))
        self.assertEqual(inserted.status_code, 200, inserted.json)
        self.assertIn('study/file.tsv', Path(self.nb).read_text())
        self.assertNotIn('study/file.tsv/file.tsv', Path(self.nb).read_text())
