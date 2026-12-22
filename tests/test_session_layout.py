"""Session-scoped destinations, repository exclusions and input safety."""

from pathlib import Path
import subprocess
import tempfile
import unittest

from gusnotebook.app import close_app, create_app
from gusnotebook.sessions import SessionStore


class SessionLayoutTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / 'Study'
        self.artifacts = self.base / 'Outputs'
        self.destination = self.artifacts / 'Study'
        self.inputs = self.base / 'Shared'
        for directory in (self.project, self.artifacts, self.inputs):
            directory.mkdir()
        app = create_app(dict(STATE_DIR=self.base / 'state', WORK_DIR=self.base,
                              AUTH_TOKEN='test', START_WATCHERS=False, TESTING=True))
        self.addCleanup(close_app, app)
        self.state = app.extensions['gusnotebook']
        self.client = app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_CLIENT_ID='browser')
        self.initial = self.state.store.current().id

    def create(self, **kwargs):
        reply = self.client.post('/api/sessions', json=dict(name='Study', root=str(self.project), **kwargs))
        self.assertEqual(reply.status_code, 200, reply.json)
        self.sid = reply.json['id']
        self.client.environ_base.update(HTTP_X_SESSION_ID=self.sid)
        return reply.json

    def edit(self, **kwargs):
        return self.client.post('/api/sessions/' + self.sid, json=kwargs)

    def output(self, kind, filename, source=None, status=200):
        reply = self.client.post('/api/data/output', json=dict(kind=kind, filename=filename, source=source))
        self.assertEqual(reply.status_code, status, reply.json)
        if status == 200:
            return Path(reply.json['path'])

    def test_stable_root_live_prompt_and_persistence(self):
        self.assertEqual(self.state.store.current().layout['organization'], 'free')
        self.assertFalse((self.base / '.gitignore').exists())
        created = self.create(instructions='Use reproducible outputs.')
        self.assertEqual(created['organization'], 'standard')
        self.assertEqual(list(self.project.iterdir()), [self.project / '.gitignore'])
        self.assertEqual(self.edit(browser_path=str(self.inputs)).status_code, 200)
        self.assertEqual(self.client.get('/api/tabs').json['session_root'], str(self.project))
        self.assertEqual(self.output('reports', 'a.html'), self.project / 'results/reports/a.html')
        self.assertFalse((self.project / 'data').exists())
        self.assertEqual(self.edit(artifacts=str(self.artifacts)).status_code, 200)
        self.assertEqual(self.output('models', 'a.bin'), self.destination / 'models/a.bin')
        self.assertEqual(self.output('notebooks', 'b.ipynb'), self.project / 'code/notebooks/b.ipynb')
        self.assertTrue((self.destination / 'models').is_dir())
        self.assertFalse((self.destination / 'models/a.bin').exists())
        restored = SessionStore(self.state.store.path)
        self.assertEqual(restored.get(self.sid).browser_path, str(self.inputs))
        self.assertEqual(restored.get(self.sid).instructions, 'Use reproducible outputs.')
        self.assertEqual(restored.get(self.sid).layout['artifacts'], str(self.destination))
        self.assertEqual(restored.get(self.initial).layout['artifacts'], '')
        reply = self.client.post('/api/prompt', json={'prompt':'make a figure'})
        hint = reply.json['layout_context']
        self.assertIn(str(self.destination), hint)
        self.assertIn('data/processed/', hint)
        self.assertNotIn(str(self.inputs), hint)
        self.assertLess(len(hint), 700)
        self.assertEqual(self.edit(artifacts='').status_code, 200)
        self.assertEqual(self.output('raw', 'original.csv'), self.project / 'data/raw/original.csv')

    def test_git_preserves_rules_tracks_tests_and_warns_on_large_staged_notebook(self):
        def git(*args):
            return subprocess.check_output(['git', '-C', str(self.project), *args], text=True)
        ignore = self.project / '.gitignore'
        ignore.write_bytes(b'# local\r\n*.scratch')
        ignore.chmod(0o640)
        self.create()
        self.assertFalse((self.project / '.git').exists())
        before = ignore.read_bytes()
        self.assertTrue(before.startswith(b'# local\r\n*.scratch\r\n'))
        self.assertEqual(ignore.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.edit(organization='standard').status_code, 200)
        self.assertEqual(before, ignore.read_bytes())
        git('init', '-q')
        for kind, name in [('raw','raw.tsv'), ('processed','p.csv'), ('models','m.bin'), ('reports','r.html'),
                           ('scripts','study.py'), ('tests','test_study.py'), ('scripts','config.scratch')]:
            self.output(kind, name).write_text('example')
        notebook = self.output('notebooks', 'study 1.ipynb')
        notebook.write_bytes(b'x' * 1024**2)
        git('add', '-A')
        self.assertEqual(set(git('ls-files').splitlines()), {'.gitignore','code/src/study.py',
                         'code/tests/test_study.py','code/notebooks/study 1.ipynb'})
        notebook.write_text('{}')
        status = self.state.git.status(str(self.project))
        self.assertEqual(status['large_notebooks'], ['code/notebooks/study 1.ipynb'])
        git('add', '-f', 'results/reports/r.html')
        self.edit(organization='standard')
        self.assertIn('results/reports/r.html', git('ls-files'))

    def test_artifacts_use_the_session_name_once_and_do_not_move_on_rename(self):
        self.create(organization='free')
        saved = self.edit(name='Trial A', artifacts=str(self.artifacts))
        folder = self.artifacts / 'Trial A'
        self.assertEqual(saved.json['artifacts'], str(folder))
        self.assertTrue(folder.is_dir())
        self.assertEqual(list(folder.iterdir()), [])
        for choice in (self.artifacts, str(folder) + '/', folder):
            self.assertEqual(self.edit(artifacts=str(choice)).json['artifacts'], str(folder))
        self.assertFalse((folder / 'Trial A').exists())
        self.assertEqual(self.edit(name='Renamed').json['artifacts'], str(folder))
        self.assertEqual(self.output('reports', 'report.html'), folder / 'results/reports/report.html')
        self.assertEqual(self.edit(artifacts='').json['artifacts'], '')
        self.assertEqual(self.output('models', 'a.bin'), self.project / 'models/a.bin')
        self.assertFalse((self.project / 'Renamed').exists())

    def test_artifacts_cannot_escape_the_parent_or_write_through_a_link(self):
        self.create()
        self.destination.symlink_to(self.inputs, target_is_directory=True)
        self.assertEqual(self.edit(artifacts=str(self.artifacts)).status_code, 400)
        self.assertEqual(self.edit(artifacts=str(self.destination)).status_code, 400)
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.destination.unlink()
        self.destination.write_text('preserve')
        self.assertEqual(self.edit(artifacts=str(self.artifacts)).status_code, 400)
        self.assertEqual(self.destination.read_text(), 'preserve')
        self.assertEqual(self.state.store.get(self.sid).layout['artifacts'], '')
        response = self.edit(name='../Group/Study', artifacts=str(self.artifacts))
        self.assertEqual(response.json['artifacts'], str(self.artifacts / 'Group-Study'))
        self.assertTrue((self.artifacts / 'Group-Study').is_dir())
        self.assertFalse((self.base / 'Group').exists())

    def test_output_permissions_checked_before_creating_the_session_folder(self):
        self.create()
        self.state.data_catalog.manage(dict(action='add', path=str(self.inputs), writable=False))
        self.assertEqual(self.edit(artifacts=str(self.inputs), allow_dataset_writes=True).status_code, 400)
        self.assertFalse((self.inputs / 'Study').exists())
        code = self.project / 'code'
        code.mkdir()
        self.assertEqual(self.edit(artifacts=str(code)).status_code, 400)
        self.assertFalse((code / 'Study').exists())

    def test_free_to_custom_and_rejected_edits(self):
        existing = self.project / 'existing.py'
        existing.write_text('keep')
        self.create(organization='free')
        self.assertFalse((self.project / '.gitignore').exists())
        self.assertEqual(self.output('scripts','foo.py'), self.project / 'foo.py')
        names = dict(code='source', data='inputs', models='checkpoints', results='publications')
        self.assertEqual(self.edit(organization='custom', folders=names).status_code, 200)
        self.assertEqual(self.output('figures','x.svg'), self.project / 'publications/figures/x.svg')
        self.assertIn('/publications/', (self.project / '.gitignore').read_text())
        self.assertEqual(self.edit(name='Changed', folders=dict(names, code='../outside')).status_code, 400)
        self.assertEqual(self.edit(artifacts=str(self.base / 'missing')).status_code, 400)
        self.assertEqual(self.state.store.get(self.sid).name, 'Study')
        self.assertEqual(existing.read_text(), 'keep')
        for bad in ('../hi.txt', '/abs', '.hidden', ''):
            self.output('raw', bad, status=400)
        self.output([], 'invalid', status=400)
        self.output('scripts', 'invalid', [], status=400)
        (self.project / 'inputs').symlink_to(self.inputs, target_is_directory=True)
        self.output('raw', 'escape.csv', status=400)
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.client.environ_base.update(HTTP_X_TERMINAL_ID='agent')
        self.assertEqual(self.edit(allow_dataset_writes=True).status_code, 403)

    def test_artifact_folder_creation_and_dataset_permissions(self):
        self.create()
        def create_folder(directory, name, writes=False):
            return self.client.post('/api/files/new', json=dict(
                directory=str(directory), name=name, kind='dir', purpose='artifacts',
                allow_dataset_writes=writes))

        self.state.data_catalog.manage(dict(action='add', path=str(self.inputs), writable=False))
        self.state.data_catalog.manage(dict(action='add', path=str(self.artifacts), writable=True))
        for parent, name, writes in [(self.inputs, 'Output', True), (self.artifacts, 'Output', False),
                                     (self.project, '../escape', False), ('relative', 'Output', False)]:
            with self.subTest(parent=parent):
                self.assertEqual(create_folder(parent, name, writes).status_code, 400)
        self.assertFalse((self.base / 'escape').exists())
        self.assertEqual(list(self.inputs.iterdir()), [])
        self.assertEqual(list(self.artifacts.iterdir()), [])
        made = create_folder(self.artifacts, 'Output', True)
        self.assertEqual(made.status_code, 200, made.json)
        self.assertTrue((self.artifacts / 'Output').is_dir())
        self.assertEqual(create_folder(self.artifacts, 'Output', True).status_code, 400)
        self.assertEqual(self.client.get('/api/data/output').json['artifacts'], '')

    def test_dataset_mirroring_and_explicit_reusable_copies(self):
        sample = self.inputs / 'raw/run1/a.csv'
        sample.parent.mkdir(parents=True)
        sample.write_text('original')
        self.state.data_catalog.manage(dict(action='add', path=str(self.inputs), name='Lab', writable=True))
        self.create(artifacts=str(self.artifacts))
        self.assertEqual(self.output('processed','p.csv',str(sample)),
                         self.destination / 'data/processed/Lab/run1/p.csv')
        self.assertEqual(self.output('processed','p.csv'), self.destination / 'data/processed/p.csv')
        self.output('standardized','a.parquet',str(sample),400)
        self.assertFalse((self.inputs / 'raw/standardized').exists())
        self.assertEqual(self.edit(artifacts=str(self.inputs)).status_code, 400)
        self.assertEqual(self.edit(allow_dataset_writes=True).status_code, 200)
        copy = self.output('standardized','a.parquet',str(sample))
        self.assertEqual(copy, self.inputs / 'raw/standardized/run1/a.parquet')
        copy.write_text('converted')
        self.output('standardized','a.parquet',str(sample),400)
        self.assertEqual(sample.read_text(), 'original')
        self.assertEqual(self.output('models','model.bin'), self.destination / 'models/model.bin')
        self.output('standardized','b.csv',str(self.inputs / 'missing'),400)
        selected = self.inputs / 'exports'
        selected.mkdir()
        self.assertEqual(self.edit(artifacts=str(selected)).status_code, 200)
        self.assertEqual(self.output('figures','plot.svg'), selected / 'Study/results/figures/plot.svg')
        self.assertEqual(self.edit(allow_dataset_writes=False).status_code, 400)
        self.assertEqual(self.edit(artifacts='', allow_dataset_writes=False).status_code, 200)

    def test_no_catalog_needed_for_session_download_and_provenance(self):
        self.create(artifacts=str(self.artifacts))
        session = self.state.store.get(self.sid)
        history = self.state.connectors.history
        history.record(session, {'name':'demo','url':'https://example.test/mcp'}, {'snapshots':True},
                       'pi', {'id':7, 'params':{'name':'query','arguments':{}}},
                       {'id':7, 'result':{'structuredContent':{'count':45}}})
        event = next(history.recent(session))
        data = dict(retrieval=event['id'], path='raw/run/inputs.json')
        saved = self.client.post('/api/data/save', json=data)
        self.assertEqual(saved.status_code, 200, saved.json)
        path = self.destination / 'data/raw/run/inputs.json'
        self.assertEqual(saved.json['absolute'], str(path))
        self.assertTrue(path.is_file())
        self.assertEqual(self.client.post('/api/data/save', json=data).status_code, 400)
        self.state.data_catalog.manage(dict(action='add',path=str(self.artifacts)))
        info = self.state.data_catalog.info('', str(path), session)
        self.assertEqual(info['retrieval']['id'], event['id'])
