"""Timeline sources, scope boundaries and attribution without workspace mutations."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from gusnotebook.agent_sessions import ClaudeHistory
from gusnotebook.app import create_app, close_app
from test_agent_sessions import write_session


class TimelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.work = self.root / 'study'
        self.work.mkdir()
        self.app = create_app(dict(WORK_DIR=str(self.work), STATE_DIR=str(self.root/'state'),
                                   AUTH_TOKEN='test', START_WATCHERS=False, TESTING=True))
        self.addCleanup(close_app, self.app)
        self.runtime = self.app.extensions['gusnotebook']
        self.runtime.agent_sessions.providers = [ClaudeHistory(self.root/'claude')]
        self.sid = self.runtime.store.current().id
        self.client = self.app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test', HTTP_X_SESSION_ID=self.sid)
        self.path = self.runtime.notebook_path
        self.doc = self.runtime.notebooks.get(self.path)
        self.cell = self.doc.to_json()['cells'][0]['id']
        self.client.post('/api/focus', json={'cell_id':self.cell})

    def events(self, **scope):
        response = self.client.get('/api/timeline', query_string=scope)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json['events']

    def test_auth_and_scope_validation(self):
        self.assertEqual(self.app.test_client().get('/api/timeline').status_code, 401)
        for args in [dict(mode='other'), dict(session='missing'),
                     dict(mode='document', document=str(self.root/'private.py'))]:
            self.assertEqual(self.client.get('/api/timeline', query_string=args).status_code, 400)

    def test_shared_request_and_separate_manual_change(self):
        self.client.post('/api/prompt', json={'prompt':'Update the rates'}, headers={'X-Terminal-Id':'t1'})
        for who, source in [({'X-Terminal-Id':'t1'}, 'rates = 0.64'), ({'X-Client-Id':'user'}, 'rates = 0.7')]:
            result = self.client.patch('/api/cells/'+self.cell, json={'source':source,'undoable':True}, headers=who)
            self.assertEqual(result.status_code, 200)
        events = self.events()
        prompt, = [x for x in events if x['kind']=='request']
        agent, manual = [x for x in events if x['kind']=='edit']
        self.assertEqual(set(prompt['origins']), {'Change history','Cell history'})
        self.assertTrue(prompt['group'])
        self.assertEqual(agent['group'],prompt['group'])
        self.assertEqual(manual['group'],'')
        self.assertEqual(manual['actor'],'You')
        self.assertIn('-rates = 0.64', manual['diff'])
        self.assertEqual([e['id'] for e in self.events()], [e['id'] for e in events])
        self.assertEqual(self.events(mode='document',document=str(self.path))[0]['cell'],self.cell)

    def test_overlapping_requests_and_session_isolation(self):
        for terminal in ('t1','t2'):
            self.client.post('/api/prompt', json={'prompt':'Run this'}, headers={'X-Terminal-Id':terminal})
        self.client.patch('/api/cells/'+self.cell,json={'source':'a = 4','undoable':True},headers={'X-Terminal-Id':'t1'})
        rows = self.events(mode='session')
        requests = [e for e in rows if e['kind']=='request']
        self.assertEqual(len(requests),2)
        self.assertNotEqual(requests[0]['group'],requests[1]['group'])
        self.assertEqual(next(e for e in rows if e['kind']=='edit')['group'],requests[0]['group'])
        other = self.runtime.store.create('other',self.work,switch=False)
        self.assertEqual(self.events(mode='session',session=other.id),[])

    def test_gspy_run_source_and_receipts_survive_a_later_edit(self):
        path = self.work/'report.gspy'
        doc = self.runtime.notebooks.get(path)
        cell = doc.add_cell('code','print(42)')['id']
        audit = {'session':self.sid,'request_id':'analysis'}
        doc.record_history(cell,'request',context=audit,prompt='Show the result')
        record = doc.begin_run(cell,'calculation','kernel','python','print(42)',context=audit)
        doc.finish_run(record,[{'name':'stdout','output_type':'stream','text':'42'}],1,{'status':'ok'})
        doc.record_history(cell,'copy',snapshot_id='receipt',producing_run_id='calculation')
        doc.record_export(cell,'receipt',str(self.work/'deck.html'))
        doc.update_cell(cell,source='print(99)')
        rows = self.events(mode='document',document=str(path))
        run, = [e for e in rows if e['kind']=='run']
        self.assertEqual(run['after'],'print(42)')
        self.assertEqual(run['body'],'42')
        self.assertEqual(run['group'],next(e['group'] for e in rows if e['kind']=='request'))
        copied, = [e for e in rows if e['kind']=='copy']
        exported, = [e for e in rows if e['kind']=='export']
        self.assertEqual(copied['run'],run['run'])
        self.assertEqual(copied['snapshot'],exported['snapshot'])
        self.assertEqual(exported['destination'],str(self.work/'deck.html'))

    def test_active_recording_read_only_and_document_selection(self):
        deck = self.work/'slides.html'
        deck.write_text('<h1>Old</h1>')
        other = self.root/'unrelated.py'
        other.write_text('before')
        history = self.runtime.history
        gid = history.begin(self.sid,'manual','Slides',[deck,other],folder=str(self.work))
        deck.write_text('<h1>New</h1>')
        other.write_text('outside')
        saved = history.directory / (gid+'.json')
        original = saved.read_bytes()
        with patch.object(history,'_save',side_effect=AssertionError('wrote undo data')):
            rows = self.events()
            change, = self.events(mode='document',document=str(deck))
        self.assertEqual(len(rows),2)
        self.assertNotIn('outside',json.dumps(rows))
        self.assertEqual(change['before'],'<h1>Old</h1>')
        self.assertEqual(change['after'],'<h1>New</h1>')
        self.assertEqual(saved.read_bytes(),original)
        self.assertEqual(history.groups[0]['documents'][str(deck)]['after'],change['before'])
        self.assertEqual(len(self.events(mode='session')),3)

    def test_conversation_without_duplicate_prompt_or_private_content(self):
        native, path = write_session(self.root/'claude', 'claude', self.work, 'Please explain')
        with path.open('a') as stream:
            stream.write(json.dumps(dict(type='assistant',message=dict(role='assistant',
                              content=[dict(type='thinking',text='Private content')])))+'\n')
        terminal = SimpleNamespace(kind='claude',id='t1',workspace=self.sid,cwd=str(self.work),project=None)
        with patch.object(self.runtime.terms,'get',return_value=terminal):
            self.client.post('/api/prompt',json={'prompt':'Please explain','session_id':native},
                             headers={'X-Terminal-Id':'t1'})
        for scope in ('folder','session'):
            rows = self.events(mode=scope)
            self.assertNotIn('Private content',str(rows))
            prompt, = [e for e in rows if e['kind']=='request']
            reply, = [e for e in rows if e['kind']=='reply']
            self.assertEqual(prompt['group'],reply['group'])
            self.assertIn('Claude conversation',prompt['origins'])

    def test_nested_project_boundaries(self):
        project = self.runtime.projects
        main = project.create('main',str(self.work))
        child = project.create('nested',main['path'])
        sibling = project.create('other',str(self.work))
        for p in [main,child,sibling]:
            project.record_agent_event(p['id'],'user_message',p['name'],session=self.sid,request_id=p['id'])
        def names(**args):
            return {e['body'] for e in self.events(**args) if e['kind']=='request'}
        self.assertEqual(names(folder=main['path']),{'main'})
        self.assertEqual(names(folder=child['path']),{'nested'})
        self.assertEqual(names(),{'main','nested','other'})
        self.assertEqual(names(mode='session'),{'main','nested','other'})

    def test_project_note_follows_the_prompt_from_its_terminal(self):
        project = self.runtime.projects.create('trial', str(self.work))
        headers = {'X-Terminal-Id':'t1'}
        terminal = SimpleNamespace(kind='codex', id='t1', workspace=self.sid,
                                   cwd=project['path'], project=project['id'])
        with patch.object(self.runtime.terms,'get',return_value=terminal):
            self.client.post('/api/prompt', json={'prompt':'Review the cohort'}, headers=headers)
        self.client.post('/api/prompt', json={'prompt':'Other work'}, headers={'X-Terminal-Id':'t2'})
        response = self.client.post('/api/projects/'+project['id']+'/notes',
                                    json={'text':'Checked exclusions'}, headers=headers)
        self.assertEqual(response.status_code,200)
        rows = self.events(mode='session')
        request, = [e for e in rows if e['body']=='Review the cohort']
        note, = [e for e in rows if e['kind']=='assistant_message']
        self.assertEqual(note['body'],'Checked exclusions')
        self.assertTrue(request['group'])
        self.assertEqual(note['group'],request['group'])

    @unittest.skipUnless(shutil.which('git'), 'Git unavailable')
    def test_git_log_respects_directory_and_leaves_index_alone(self):
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.work),*args],stderr=subprocess.DEVNULL)
        git('init')
        sub = self.work/'sub'
        sub.mkdir()
        (sub/'notes.md').write_text('Original')
        git('add','sub')
        git('-c','user.name=Test','-c','user.email=test@example.com','commit','-m','First notes')
        (sub/'notes.md').write_text('Staged')
        git('add','sub')
        before = git('diff','--cached')
        self.assertEqual([e['title'] for e in self.events(folder=str(sub)) if e['kind']=='commit'],['First notes'])
        self.assertEqual(git('diff','--cached'),before)


if __name__ == '__main__':
    unittest.main()
