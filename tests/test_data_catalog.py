"""Host-local catalog, including scoped MCP export and offline folders."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from gusnotebook import terminals
from gusnotebook.app import create_app, close_app
from gusnotebook.data_catalog import DataCatalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = self.root / 'data'
        self.archive = self.root / 'archive'
        self.data.mkdir()
        self.archive.mkdir()
        self.app = create_app(dict(STATE_DIR=Path(temp.name) / 'state', WORK_DIR=self.root,
                                   AUTH_TOKEN='test', START_WATCHERS=False, TESTING=True))
        self.addCleanup(close_app, self.app)
        self.state = self.app.extensions['gusnotebook']
        self.session = self.state.store.current()
        self.client = self.app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_SESSION_ID=self.session.id)
        self.browser = {'X-Client-Id': 'browser'}

    def manage(self, **data):
        response = self.client.post('/api/data/sources', headers=self.browser, json=data)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def add(self, path, writable=True):
        return self.manage(action='add', path=str(path), writable=writable)['id']

    def retrieve(self, saved=True):
        history = self.state.connectors.history
        history.record(self.session, {'name':'demo', 'url':'https://example.test/mcp'}, {'snapshots':saved},
                       'pi', {'id':7, 'params':{'name':'samples','arguments':{'studyId':'demo-study', 'token':'secret'}}},
                       {'id':7, 'result':{'structuredContent':{'release':'v2', 'count':45}}})
        return next(history.recent(self.session))

    def save(self, event, **data):
        return self.client.post('/api/data/save', json=dict(retrieval=event['id'], **data))

    def test_defaults_and_offline_sources_persist(self):
        self.assertEqual(self.client.get('/api/data/sources').json['sources'], [])
        self.assertEqual(self.client.post('/api/data/sources', json={}).status_code, 403)
        self.assertEqual(self.client.post('/api/data/sources', headers=self.browser,
                                         json=dict(action='add', path='relative')).status_code, 400)
        first = self.add(self.data)
        second = self.add(self.archive)
        self.manage(action='edit', id=second, name='Bucket', writable=True, default=True)
        self.archive.rename(self.root / 'disconnected')
        restored = DataCatalog(self.state.data_catalog.settings).sources()
        self.assertEqual([s['id'] for s in restored if s['default']], [second])
        self.assertEqual(self.save(self.retrieve(), source=second).status_code, 400)
        self.assertFalse(self.archive.exists())
        self.assertEqual(list(self.data.iterdir()), [])
        self.manage(action='remove', id=second)
        self.assertEqual(self.state.data_catalog.sources()[0]['id'], first)
        self.assertTrue(self.state.data_catalog.sources()[0]['default'])

    def test_directory_pages_search_and_metadata(self):
        self.add(self.data)
        self.add(self.archive, False)
        nested = self.archive / 'datasets'
        nested.mkdir()
        (nested / 'Sample.csv').write_text('a,b\n1,2\n')
        (self.data / 'test.csv').write_text('id\n1\n')
        (self.data / '.hidden').write_text('invisible')
        (self.data / 'bad.parquet').write_bytes(b'not a parquet file')
        pq.write_table(pa.table(dict(id=[1, 2])), self.data / 'ids.parquet')
        page = self.client.get('/api/data/list?limit=2').json
        self.assertTrue(page['more'])
        last = self.client.get('/api/data/list?offset=2&limit=2').json
        self.assertFalse(last['more'])
        self.assertEqual({i['name'] for i in page['items'] + last['items']}, {'test.csv', 'bad.parquet', 'ids.parquet'})
        self.assertEqual(self.client.get('/api/data/list?q=SAMPLE').json['items'][0]['path'], 'datasets/Sample.csv')
        self.assertEqual(self.client.get('/api/data/info?path=ids.parquet').json['rows'], 2)
        self.assertIn('schema_error', self.client.get('/api/data/info?path=bad.parquet').json)
        path = nested / 'Sample.csv'
        result = self.client.post('/api/data/register', json=dict(path=str(path), note='raw input')).json
        self.assertEqual(result['note'], 'raw input')
        self.assertEqual(result['column_count'], 2)
        self.assertNotIn('rows', result)
        self.assertEqual(list(nested.iterdir()), [path])
        path.write_text('a,b,c\n')
        updated = self.client.get('/api/data/info', query_string=dict(path=str(path))).json
        self.assertTrue(updated['changed'])
        self.assertNotIn('note', updated)

    def test_reject_escape_read_only_and_missing_mount(self):
        first = self.add(self.data)
        second = self.add(self.archive, False)
        event = self.retrieve()
        (self.data / 'link').symlink_to(self.archive, target_is_directory=True)
        outside = self.archive / 'sensitive.csv'
        outside.write_text('id\n')
        (self.data / 'file.csv').symlink_to(outside)
        self.assertEqual(self.client.get('/api/data/list').json['items'], [])
        for path in ('../archive/sensitive.csv', 'link/sensitive.csv', 'file.csv', str(self.root / 'secret')):
            self.assertEqual(self.client.get('/api/data/info', query_string=dict(path=path)).status_code, 400)
        for path in ('../escape.json', 'link/escape.json', '/escape.json', '.hidden/item.json', 'test.txt'):
            self.assertEqual(self.save(event, source=first, path=path).status_code, 400)
        self.assertEqual(self.save(event, source=second).status_code, 400)
        self.assertEqual(list(self.archive.iterdir()), [outside])
        self.assertFalse((self.root / 'escape.json').exists())
        (self.data / 'restricted').mkdir()
        self.add(self.data / 'restricted', False)
        self.assertEqual(self.save(event, source=first, path='restricted/child.json').status_code, 400)
        with patch('os.path.ismount', side_effect=lambda p: Path(p) == self.data):
            self.manage(action='remove', id=first)
            mounted = self.add(self.data)
        with patch('os.path.ismount', return_value=False):
            self.assertEqual(self.save(event, source=mounted, path='offline/data.json').status_code, 400)
        self.assertFalse((self.data / 'offline').exists())

    def test_save_provenance_import_and_session_boundary(self):
        source = self.add(self.data)
        self.assertEqual(self.save(self.retrieve(False)).status_code, 400)
        event = self.retrieve()
        saved = self.save(event, source=source, path='raw/samples.json')
        self.assertEqual(saved.status_code, 200, saved.json)
        file = Path(saved.json['absolute'])
        self.assertEqual(file, self.data / 'raw/samples.json')
        self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), event['sha256'])
        self.assertEqual(self.save(event, source=source, path='raw/samples.json').status_code, 400)
        info = self.client.get('/api/data/info?path=raw/samples.json').json
        self.assertEqual(info['retrieval']['dataset'], 'demo-study')
        self.assertNotIn('secret', json.dumps(info))
        cell = self.client.post('/api/data/insert', json=dict(path='raw/samples.json')).json
        doc = self.state.notebooks.get(cell['notebook'])
        source = doc.cell_json(cell['id'])['source']
        self.assertIn(str(file), source)
        self.assertIn(event['sha256'], source)
        self.assertIsNone(doc.cell_json(cell['id'])['execution_count'])
        other = self.state.store.create('Other', self.root)
        headers = {'X-Session-Id':other.id}
        self.assertNotIn('retrieval', self.client.get('/api/data/info?path=raw/samples.json', headers=headers).json)
        self.assertEqual(self.client.post('/api/data/save', headers=headers, json=dict(retrieval=event['id'])).status_code, 400)
        file.write_text('{"changed": true}')
        info = self.client.get('/api/data/info?path=raw/samples.json').json
        self.assertTrue(info['changed'])
        self.assertNotIn('retrieval', info)

    def test_agent_context_is_constant_size(self):
        self.add(self.data)
        (self.data / 'confidential.csv').write_text('id\n')
        with self.app.app_context(), patch.object(terminals, 'claude_args', return_value=[]) as args:
            terminals.command_for('claude', workspace=self.session.id)
            prompt = args.call_args.args[0]
            self.assertIn('gusnb data sources', prompt)
            self.assertNotIn('confidential', prompt)
            self.assertNotIn(str(self.data), prompt)
            self.state.data_catalog.settings.write_text('broken')
            terminals.command_for('claude', workspace=self.session.id)
            self.assertNotIn('gusnb data sources', str(args.call_args))


if __name__ == '__main__':
    unittest.main()
