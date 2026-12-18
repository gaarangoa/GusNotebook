"""MCP setup uses disposable state and a loopback server, never a real provider."""

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from gusnotebook import connectors, terminals
from gusnotebook.app import create_app, close_app


class MCPServer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, **fields):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(fields).encode())

    def do_GET(self):
        origin = self.server.url
        if self.path == '/resource':
            return self.respond(resource=origin + '/oauth', authorization_servers=[origin])
        if self.path == '/.well-known/oauth-authorization-server':
            return self.respond(issuer=origin, authorization_endpoint=origin + '/authorize',
                                registration_endpoint=origin + '/register', token_endpoint=origin + '/token',
                                code_challenge_methods_supported=['S256'])
        if self.path.startswith('/authorize?'):
            params = parse_qs(urlsplit(self.path).query)
            self.server.challenge = params['code_challenge'][0]
            self.send_response(302)
            self.send_header('Location', params['redirect_uri'][0] + '?' +
                             urlencode(dict(state=params['state'][0], code='one-time-code', iss=origin)))
            self.end_headers()
            return
        self.send_error(404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        if self.path == '/register':
            self.server.redirect = json.loads(raw)['redirect_uris'][0]
            return self.respond(client_id='public-client')
        if self.path == '/token':
            fields = parse_qs(raw.decode())
            if fields.get('grant_type') == ['refresh_token'] and fields['refresh_token'] == ['renew']:
                self.server.renewed = True
                return self.respond(token_type='Bearer', access_token='renewed', expires_in=1800, refresh_token='next')
            digest = hashlib.sha256(fields['code_verifier'][0].encode()).digest()
            if (base64.urlsafe_b64encode(digest).decode().rstrip('=') != self.server.challenge
                    or fields['code'] != ['one-time-code'] or fields['redirect_uri'] != [self.server.redirect]
                    or fields['client_id'] != ['public-client'] or fields['resource'] != [self.server.url + '/oauth']):
                return self.send_error(400)
            return self.respond(token_type='Bearer', access_token='signed-in', expires_in=1800, refresh_token='renew')
        message = json.loads(raw)
        self.server.requests.append((self.path, message['method'], self.headers.get('Authorization')))
        if self.path == '/redirect':
            self.send_response(307)
            self.send_header('Location', self.server.url + '/mcp')
            self.end_headers()
            return
        if (message.get("params", {}).get("name") == "denied" or
                (message["method"] == "tools/list" and getattr(self.server, "deny_list", False))):
            self.send_response(403)
            self.send_header("WWW-Authenticate", 'Bearer error="insufficient_scope"')
            self.end_headers()
            return
        if self.path == '/auth' and self.headers.get('Authorization') != 'Bearer test-key':
            self.send_error(401)
            return
        if self.path == '/oauth' and message['method'] == 'tools/list':
            expected = 'renewed' if getattr(self.server, 'renewed', False) else 'signed-in'
            if self.headers.get('Authorization') != 'Bearer ' + expected:
                self.send_response(401)
                self.send_header('WWW-Authenticate', f'Bearer resource_metadata="{self.server.url}/resource", scope="read"')
                self.end_headers()
                return
        payload = dict(jsonrpc='2.0', id=message.get('id'), result={
            'protocolVersion': '2025-11-25', 'capabilities': {'tools': {}},
            'serverInfo': {'name': 'fixture', 'version': '1.0'},
        })
        if message['method'] == 'tools/list':
            payload['result'] = {'tools': [{'name':'hello', 'description':'Say hello',
                                            'inputSchema':{'type':'object', 'properties':{}}}]}
        if message['method'] == 'tools/call':
            payload['result'] = {'content': [{'type':'text', 'text':'Hello from the connector'}]}
        self.send_response(200 if 'id' in message else 202)
        self.send_header('Content-Type', 'text/event-stream' if self.path == '/stream' else 'application/json')
        self.end_headers()
        if 'id' in message:
            body = json.dumps(payload).encode()
            if self.path == '/stream':
                body = b': welcome\n\nevent: message\ndata: ' + body + b'\n\n'
            self.wfile.write(b'{}' if self.path == '/docs' else body)


def serve():
    server = ThreadingHTTPServer(('127.0.0.1', 0), MCPServer)
    server.url = 'http://127.0.0.1:' + str(server.server_port)
    server.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / 'state'
        self.mcp = serve()
        self.addCleanup(self.mcp.server_close)
        self.addCleanup(self.mcp.shutdown)
        self.app = create_app(dict(STATE_DIR=self.state, WORK_DIR=self.root,
                                   AUTH_TOKEN='test', START_WATCHERS=False))
        self.addCleanup(close_app, self.app)
        self.runtime = self.app.extensions['gusnotebook']
        self.client = self.app.test_client()
        self.client.environ_base.update(HTTP_AUTHORIZATION='Bearer test',
                                        HTTP_X_SESSION_ID=self.runtime.store.current().id)
        self.terminal = 'agent-a'
        self.browser = {'X-Client-Id': 'browser'}
        self.agent = {'X-Terminal-Id': self.terminal}
        self.chat = unittest.mock.Mock(alive=True, kind='codex', workspace=self.runtime.store.current().id)
        mock = patch.object(self.runtime.terms, 'get', side_effect=lambda t: self.chat if t == self.terminal else None)
        mock.start()
        self.addCleanup(mock.stop)

    def setup(self, action, **values):
        return self.client.post('/api/connectors/setup', headers=self.browser,
                                json=dict(action=action, terminal=self.terminal, **values))

    def propose(self, request, **values):
        return self.client.post('/api/connectors/propose', headers=self.agent,
                                json=dict(id=request, name='demo', **values))

    def current(self):
        return self.client.get('/api/connectors').json

    def begin(self):
        return self.setup('begin', source=self.mcp.url + '/docs').json['id']

    def register(self, **values):
        request = self.begin()
        self.assertEqual(self.propose(request, **values).status_code, 200)
        revision = self.current()['pending'][0]['revision']
        result = self.setup('approve', id=request, revision=revision)
        self.assertEqual(result.status_code, 200, result.json)
        return result.json

    def manage(self, action):
        return self.client.post('/api/connectors/demo/manage', headers=self.browser, json={'action': action})

    def test_only_gusnotebook_registrations_are_listed(self):
        with patch.dict(os.environ, {key: str(self.root) for key in
                                    ("CLAUDE_CONFIG_DIR", "PI_CODING_AGENT_DIR", "CODEX_HOME")}):
            (self.root / 'config.toml').write_text('[mcp_servers.library]\nurl = "https://private"\n')
            (self.root / '.claude.json').write_text('{"mcpServers":{"tasks":{"env":{"key":"secret"}}}}')
            (self.root / 'mcp.json').write_text('{"mcpServers":{"notes":{"command":"private"}}}')
            self.assertEqual(self.current(), {'connectors': [], 'pending': []})
            saved = self.register(url=self.mcp.url + '/mcp')
            self.assertEqual(self.current(), {'connectors': [saved], 'pending': []})

    def test_untrusted_url_stale_approval_and_workspace_isolation(self):
        for bad in ['file:///etc/passwd', 'http://user:key@bad.test', 'https://host/?token=data',
                    'https://host/#key', 'javascript:bad', 'http://host/\n', 'https://host/${NB_TOKEN}']:
            self.assertEqual(self.setup('begin', source=bad).status_code, 400)
        request = self.begin()
        self.agent['X-Session-Id'] = 'wrong'
        self.assertEqual(self.propose(request, url=self.mcp.url).status_code, 403)
        self.assertEqual(self.client.get('/api/connectors', headers=self.agent).json['pending'], [])
        del self.agent['X-Session-Id']
        self.assertEqual(self.propose(request, url=self.mcp.url).status_code, 200)
        stale = self.current()['pending'][0]
        self.assertEqual(self.client.post('/api/connectors/setup', headers=self.agent,
                         json=dict(stale, action='approve')).status_code, 403)
        self.propose(request, url=self.mcp.url + '/stream')
        self.assertEqual(self.setup('approve', id=request, revision=stale['revision']).status_code, 400)
        self.assertEqual(self.current()['connectors'], [])
        self.assertEqual(self.mcp.requests, [])
        self.setup('cancel', id=request)
        self.assertEqual(self.propose(request, url=self.mcp.url).status_code, 400)

    def test_probe_wrong_site_redirect_auth_and_duplicate(self):
        request = self.begin()
        for suffix in ['/docs', '/redirect']:
            self.propose(request, url=self.mcp.url + suffix)
            revision = self.current()['pending'][0]['revision']
            self.assertEqual(self.setup('approve', id=request, revision=revision).status_code, 400)
            self.assertFalse(self.current()['connectors'])
        self.assertEqual(len(self.mcp.requests), 2)
        self.setup('cancel', id=request)
        result = self.register(url=self.mcp.url + '/auth')
        self.assertEqual(result['status'], 'auth-required')
        self.assertEqual(self.propose(self.begin(), url=self.mcp.url).status_code, 400)

    def test_recheck_keeps_previous_registration_and_reports_failure(self):
        self.register(url=self.mcp.url + '/mcp')
        with patch.object(connectors, 'check', side_effect=connectors.ConnectorError("Server unavailable")):
            self.assertEqual(self.manage('check').status_code, 200)
        self.assertEqual(self.current()['connectors'][0]['status'], 'failed')
        self.assertEqual(self.manage('check').status_code, 200)
        row = self.current()['connectors'][0]
        self.assertEqual(row['status'], 'verified')
        self.assertNotIn('error', row)

    def test_rejects_credentials_and_invalid_commands(self):
        request = self.begin()
        for args in [[], ['npx', '--api-key', 'example'], ['cmd', 'Bearer secret'],
                     ['cmd', '${NB_TOKEN}'], ['cmd', 'https://user:secret@host/mcp']]:
            self.assertEqual(self.propose(request, stdio=args).status_code, 400)
        self.assertEqual(self.propose(request, url='http://insecure.example/mcp', bearer=True).status_code, 400)
        self.assertEqual(self.mcp.requests, [])

    @patch('shutil.which', return_value='/fake/agent')
    def test_all_agents_and_removal(self, _):
        endpoint = self.mcp.url + '/stream'
        self.assertEqual(self.register(url=endpoint)['status'], 'verified')
        self.assertEqual(self.mcp.requests, [('/stream', m, None) for m in
                                             ('initialize', 'notifications/initialized', 'tools/list')])
        self.assertFalse(self.current()['pending'])
        self.assertEqual(connectors.Connectors(self.state / 'connectors.json', store=self.runtime.store).records(), self.current()['connectors'])
        self.client.post('/api/settings', json={'pi_model': 'small'})
        pi_file = self.state / 'pi' / 'mcp.json'
        pi_file.parent.mkdir(exist_ok=True)
        pi_file.write_text('{"mcpServers":{"other":{"enabled":false}}}')
        with self.app.app_context():
            codex = terminals.command_for('codex')
            self.assertIn('mcp_servers.gusnb_demo.url="http://127.0.0.1:', ' '.join(codex))
            self.assertNotIn(endpoint, str(codex))
            claude = terminals.command_for('claude')
            config = json.loads(claude[claude.index('--mcp-config') + 1])['mcpServers']['gusnb_demo']
            self.assertEqual(config['type'], 'http')
            self.assertTrue(config['url'].endswith('/claude'))
            pi = terminals.command_for('pi')
            self.assertNotIn('--no-mcp', pi)
            self.assertIn('builtin:mcp', pi)
            self.assertIn('builtin:tool-search', pi)
            self.assertIn('tool_search', pi[pi.index('--tools') + 1])
            private = Path(pi[pi.index('--agent-dir')+1]) / 'mcp.json'
            config = json.loads(private.read_text())['mcpServers']['gusnb_demo']
            self.assertEqual(config['exposure'], 'deferred')
            self.assertTrue(config['url'].endswith('/pi'))
            self.assertEqual(terminals.command_for('shell'), terminals.SHELL_COMMAND)
            self.manage('disable')
            self.assertEqual(json.loads(pi_file.read_text())['mcpServers'], {'other':{'enabled':False}})
            self.assertNotIn('--mcp-config', terminals.command_for('claude'))
            self.assertIn('--no-mcp', terminals.command_for('pi'))
            self.assertEqual(json.loads(pi_file.read_text())['mcpServers'], {'other':{'enabled':False}})
            self.manage('enable')
            self.assertEqual(self.manage('check').status_code, 200)
            self.manage('remove')
            self.assertFalse(self.current()['connectors'])
            self.assertNotIn('gusnb_demo', str(terminals.command_for('codex')))

    def test_environment_reference_only(self):
        variable = 'GUSNB_MCP_DEMO_TOKEN'
        self.assertEqual(self.register(url=self.mcp.url + '/auth', bearer=True)['status'], 'missing-token')
        self.assertEqual(self.runtime.connectors.servers('codex'), {})
        with patch.dict(os.environ, {variable:'test-key'}):
            self.manage('check')
            self.assertEqual(self.current()['connectors'][0]['status'], 'verified')
            for provider in ['pi', 'codex', 'claude']:
                config = self.runtime.connectors.servers(provider)
                self.assertIn('GUSNB_LINK_', str(config))
                self.assertNotIn(variable, str(config))
                self.assertNotIn('test-key', str(config))
            self.assertNotIn('test-key', str(self.current()))
            self.assertNotIn('test-key', (self.state / 'connectors.json').read_text())

    def test_stdio_is_argv_only_and_never_executed_by_setup(self):
        marker = self.root / 'not-run'
        args = ['touch', str(marker)]
        self.assertEqual(self.register(stdio=args)['status'], 'registered')
        for provider in ['pi', 'codex', 'claude']:
            config = self.runtime.connectors.servers(provider)['gusnb_demo']
            self.assertEqual(config['args'][-2:], args)
            self.assertIn('connector_stdio.py', str(config))
        self.assertFalse(marker.exists())

    def auth(self, action, headers=None, **values):
        return self.client.post('/api/connectors/demo/auth', headers=headers or self.browser,
                                json=dict(action=action, **values))

    def test_direct_token_verify_forward_and_forget(self):
        url = self.mcp.url + '/auth'
        self.assertEqual(self.client.post('/api/connectors', headers=self.agent,
                         json=dict(name='demo', url=url)).status_code, 403)
        result = self.client.post('/api/connectors', headers=self.browser, json=dict(name='demo', url=url))
        self.assertEqual(result.json['status'], 'auth-required')
        library = self.runtime.connectors
        self.assertEqual(library.servers('codex'), {})
        self.assertEqual(self.auth('token', headers={**self.agent, **self.browser}, url=url,
                                   token='test-key').status_code, 403)
        for bad in ('bad header\r\n', 'invalid', None):
            self.assertEqual(self.auth('token', url=url, token=bad).status_code, 400)
        self.assertEqual(self.auth('token', url=url + 'other', token='test-key').status_code, 400)
        self.assertFalse(library.environment('pi'))
        self.assertEqual(self.auth('token', url=url, token='test-key').status_code, 200)
        self.assertEqual(self.current()['connectors'][0]['auth'], 'token')
        credential, = (self.state / 'connector-credentials').iterdir()
        self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('test-key', str(self.current()) + str(library.environment('pi')))
        self.assertNotIn('test-key', (self.state / 'connectors.json').read_text())
        self.assertFalse((self.state / 'pi/mcp.json').exists())
        for kind in ('codex', 'claude', 'pi'):
            config = library.servers(kind)['gusnb_demo']
            self.assertNotIn('test-key', str(config))
            self.assertIn(next(iter(library.environment('pi'))), str(config))
        request = Request(config['url'], json.dumps(dict(jsonrpc='2.0', id=1, method='tools/list')).encode())
        with self.assertRaises(HTTPError):
            urlopen(request)
        request.add_header('Authorization', 'Bearer ' + next(iter(library.environment('pi').values())))
        with urlopen(request) as stream:
            self.assertEqual(json.load(stream)['result']['tools'][0]['name'], 'hello')
        self.assertEqual(self.mcp.requests[-1], ('/auth', 'tools/list', 'Bearer test-key'))
        self.assertEqual(self.auth('token', url=url, token='bad').status_code, 400)
        self.assertTrue(credential.exists())
        self.assertEqual(self.manage('disconnect').status_code, 200)
        self.assertFalse(credential.exists())
        self.assertEqual(library.servers('pi'), {})
        with self.assertRaises(HTTPError):
            urlopen(request)

    def test_oauth_challenge_pkce_replay_and_refresh(self):
        url = self.mcp.url + '/oauth'
        self.assertEqual(self.register(url=url)['status'], 'auth-required')
        flow = self.auth('start', url=url).json
        query = parse_qs(urlsplit(flow['url']).query)
        self.assertEqual(query['scope'], ['read'])
        self.assertEqual(query['resource'], [url])
        self.mcp.challenge = query['code_challenge'][0]
        result = dict(redirect=self.mcp.redirect, code='one-time-code', state=flow['state'], iss=self.mcp.url)
        for field in ('state', 'redirect', 'iss'):
            self.assertEqual(self.auth('finish', **dict(result, **{field:'wrong'})).status_code, 400)
        self.assertEqual(self.auth('finish', headers={'X-Client-Id':'other'}, **result).status_code, 400)
        self.assertEqual(self.auth('finish', **result).status_code, 200)
        self.assertEqual(self.auth('finish', **result).status_code, 400)
        self.assertEqual(self.current()['connectors'][0]['auth'], 'oauth')
        self.assertNotIn('signed-in', str(self.current()))
        library = self.runtime.connectors
        ref = library._load()['demo']['credential']
        self.assertEqual(library.access(ref), (url, 'signed-in'))
        self.assertEqual(library.access(ref, rejected='signed-in'), (url, 'renewed'))
        self.assertEqual(library.access(ref, rejected='signed-in'), (url, 'renewed'))
        self.assertEqual(self.manage('check').status_code, 200)
        self.assertEqual(self.current()['connectors'][0]['status'], 'verified')
        self.manage('remove')
        self.assertFalse(library.credentials.path(ref).exists())

    def test_restart_expiration_and_auth_boundary(self):
        url = self.mcp.url + '/auth'
        self.register(url=url, bearer=True)
        self.assertEqual(self.auth('token', url=url, token='test-key').status_code, 200)
        lib = connectors.Connectors(self.state / 'connectors.json', store=self.runtime.store)
        self.addCleanup(lib.relay.close)
        self.assertEqual(lib.records(), self.current()['connectors'])
        self.assertTrue(lib.servers('pi'))
        self.assertNotEqual(lib.environment('pi'), self.runtime.connectors.environment('pi'))
        self.assertEqual(self.manage('disable').status_code, 200)
        self.assertFalse(lib.environment('pi'))
        self.assertFalse(lib.servers('claude'))
        self.assertEqual(self.manage('enable').status_code, 200)
        ref = lib._load()['demo']['credential']
        lib.credentials.save(ref, dict(resource=url, access_token='expired', expires_at=1))
        self.assertFalse(lib.servers('codex'))
        self.assertEqual(lib.records()[0]['status'], 'auth-required')
        self.assertFalse(lib.environment('pi'))
        lib.credentials.save(ref, dict(resource=url + '-different', access_token='test-key'))
        self.assertFalse(lib.servers('pi'))
        self.assertEqual(lib.records()[0]['status'], 'auth-required')
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.post('/api/connectors/demo/auth',
                         headers=self.browser, json={'action':'start'}).status_code, 401)
        page = anonymous.get('/connectors/callback/test?state=unused&code=example',
                             headers={'Sec-Fetch-Mode':'navigate', 'Sec-Fetch-Dest':'document',
                                      'Sec-Fetch-Site':'cross-site'})
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'example', page.data)
        self.assertNotIn(b'test-key', page.data)
        self.assertEqual(anonymous.get('/api/connectors').status_code, 401)

    def invoke(self, name, provider='codex', terminal_id=None, **args):
        library = self.runtime.connectors
        config = library.servers(provider)['gusnb_demo']
        token = next(iter(library.environment(provider, terminal_id=terminal_id).values()))
        body = dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=name, arguments=args))
        req = Request(config['url'], json.dumps(body).encode(),
                      headers={'Authorization':'Bearer ' + token, 'Content-Type':'application/json'})
        with urlopen(req, timeout=4) as response:
            response.read()
        return req

    def test_data_selection_blocks_only_the_restricted_turn(self):
        self.register(url=self.mcp.url + '/mcp')
        session = self.runtime.store.current()
        path = str(self.root / 'study.ipynb')
        self.runtime.store.add_tab(path, session.id)
        self.runtime.store.set_document_data(session.id, path, [dict(path=str(self.root), folder=True)])
        self.runtime.connectors.relay.terminal_for = self.runtime.terms.get
        self.chat.document_turn = ('previous', None, [])
        self.invoke('allowed', terminal_id=self.terminal)
        self.chat.document_turn = ('current', path, session.document_data[path])
        self.runtime.store.set_document_data(session.id, path, [])
        with self.assertRaises(HTTPError) as denied:
            self.invoke('denied', terminal_id=self.terminal)
        self.assertEqual(denied.exception.code, 403)
        self.chat.document_turn = None
        self.invoke('allowed', terminal_id=self.terminal)
        self.assertEqual(len([r for r in self.mcp.requests if r[1] == 'tools/call']), 2)

    def test_forbidden_tool_and_discovery_preserve_working_grants(self):
        url = self.mcp.url + '/auth'
        self.register(url=url)
        self.auth('token', url=url, token='test-key')
        self.invoke('allowed')
        with self.assertRaises(HTTPError) as denied:
            self.invoke('denied')
        self.assertEqual(denied.exception.code, 403)
        self.mcp.deny_list = True
        self.manage('check')
        self.assertEqual(self.current()['connectors'][0]['status'], 'verified')
        for agent in ('codex', 'pi', 'claude'):
            self.invoke('allowed', agent)
        self.assertEqual(len([r for r in self.mcp.requests if r[1] == 'tools/call']), 5)
        events = list(self.runtime.connectors.history.recent(self.runtime.store.current()))
        self.assertEqual(events[-2]['status'], 'permission denied')
        self.assertTrue(all(not e['saved'] for e in events))

    def test_session_default_and_revocation(self):
        library = self.runtime.connectors
        primary = self.runtime.store.current()
        existing = self.runtime.store.create('Existing', self.root, switch=False)
        self.register(url=self.mcp.url + '/mcp')
        req = self.invoke('hello')
        other = self.runtime.store.create('Second', self.root)
        self.assertTrue(self.current()['connectors'][0]['enabled'])
        for session in (existing, other):
            self.assertTrue(library.records(session.id)[0]['enabled'])
            self.assertFalse(library.records(session.id)[0]['snapshots'])
            for agent in ('codex', 'pi', 'claude'):
                self.assertTrue(library.servers(agent, session.id))
                self.assertTrue(library.environment(agent, session.id))
        self.assertEqual(list(library.history.recent(other)), [])
        self.assertNotEqual(library.environment('pi', primary.id), library.environment('pi', other.id))
        library.change('demo', 'disable', primary.id)
        with self.assertRaises(HTTPError):
            urlopen(req)
        for agent in ('codex', 'pi', 'claude'):
            self.assertFalse(library.servers(agent, primary.id))
            self.assertFalse(library.environment(agent, primary.id))
        self.assertTrue(library.servers('pi', other.id))
        library.change('demo', 'enable', primary.id)
        with self.assertRaises(HTTPError):
            urlopen(req)
        self.assertTrue(library.servers('codex', primary.id))
        library.change('demo', 'disable', other.id)
        self.runtime.store.delete(other.id)
        replacement = self.runtime.store.create('Second', self.root)
        self.assertTrue(library.servers('pi', replacement.id))

    def test_saved_retrieval_to_real_notebook_and_export(self):
        from gusnotebook.output_export import render, snapshot
        self.register(url=self.mcp.url + '/stream')
        self.manage('save-results')
        self.invoke('samples', studyId='study-a', token='hidden', nested={'patientID':'private'})
        event, = self.client.get('/api/connectors/activity').json['events']
        self.assertTrue(event['saved'])
        self.assertNotIn('hidden', str(event))
        self.assertNotIn('private', str(event['arguments']))
        self.assertEqual(event['dataset'], 'study-a')
        link = '/api/connectors/activity/' + event['id'] + '/import'
        response = self.client.post(link, json={}, headers=self.browser)
        self.assertEqual(response.status_code, 200, response.json)
        first = response.json
        path = first['notebook']
        doc = self.runtime.notebooks.get(path)
        self.assertIsNone(doc.cell_json(first['id'])['execution_count'])
        def run(cell):
            result = self.client.post('/api/cells/' + cell['id'] + '/run', json={})
            self.assertEqual(result.status_code, 200, result.json)
            self.assertFalse(any(o['output_type'] == 'error' for o in result.json['outputs']), result.json)
        run(first)
        transform = doc.add_cell(source=f"samples = {first['variable']}['content']")
        run(transform)
        final = doc.add_cell(source='len(samples)')
        run(final)
        runs = doc.cell_history(final['id'])['events']
        payload = snapshot(path, doc.cell_json(final['id']), runs)
        receipt, = payload['mcp_sources']
        self.assertEqual(receipt['sha256'], event['sha256'])
        self.assertEqual([row['cell'] for row in receipt['cells']], [first['id'], transform['id'], final['id']])
        html = render(payload)
        self.assertIn('data-gusnb-sources', html)
        self.assertIn('study-a', html)
        self.assertNotIn('Hello from the connector', html)
        response = self.client.get('/api/timeline?mode=session')
        self.assertEqual(response.status_code, 200)
        related = [e['kind'] for e in response.json['events'] if event['id'] in e.get('retrievals', [])]
        self.assertIn('mcp', related)
        self.assertIn('created', related)
        self.assertEqual(related.count('run'), 3)
        run(doc.add_cell(source='samples = []'))
        run(final)
        self.assertFalse(doc.cell_history(final['id'])['events'][-1].get('mcp_sources'))
        _, saved = self.runtime.connectors.history.snapshot(self.runtime.store.current(), event['id'])
        saved.write_text('changed')
        self.assertEqual(self.client.post(link, json={}).status_code, 400)

    def test_stdio_bridge_records_only_tool_calls(self):
        import subprocess
        import sys
        script = self.root / 'fixture.py'
        script.write_text('import sys, json\nfor line in sys.stdin:\n'
                          '    msg = json.loads(line)\n'
                          '    print(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":{"version":"v1"}}), flush=True)\n')
        self.register(stdio=[sys.executable, str(script)])
        lib = self.runtime.connectors
        config = lib.servers('claude')['gusnb_demo']
        child = subprocess.Popen([config['command'], *config['args']], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, env={**os.environ, **lib.environment('claude')})
        try:
            session = self.runtime.store.current()
            path = str(self.root / 'study.ipynb')
            self.runtime.store.add_tab(path, session.id)
            self.runtime.store.set_document_data(session.id, path, [dict(path=str(self.root), folder=True)])
            for method in ('tools/list', 'tools/call', 'tools/call'):
                child.stdin.write(json.dumps(dict(jsonrpc='2.0', id=1, method=method,
                                       params={'name':'samples','arguments':{'study':'study-a'}})).encode() + b'\n')
                child.stdin.flush()
                message = json.loads(child.stdout.readline())
                if method == 'tools/call' and session.document_data:
                    self.assertIn('denied', message['error']['message'])
                    self.runtime.store.set_document_data(session.id, path, [])
                else:
                    self.assertEqual(message['result']['version'], 'v1')
        finally:
            child.stdin.close()
            child.wait(timeout=5)
            child.stdout.close()
        event, = lib.history.recent(self.runtime.store.current())
        self.assertEqual((event['version'], event['dataset'], event['agent']), ('v1','study-a','claude'))
        self.assertFalse(event['saved'])

    def test_old_registrations_and_session_choices_survive_restart(self):
        from gusnotebook.sessions import SessionStore
        path = self.state / 'connectors.json'
        path.write_text(json.dumps(dict(demo=dict(name='demo', url=self.mcp.url, enabled=True, status='verified'))))
        self.assertTrue(self.current()['connectors'][0]['enabled'])
        self.assertTrue(self.runtime.connectors.servers('codex'))
        self.manage('save-results')
        opted_out = self.runtime.store.create('Disabled here', self.root, switch=False)
        self.runtime.connectors.change('demo', 'disable', opted_out.id)
        store = SessionStore(self.state / 'sessions.json')
        restored = connectors.Connectors(path, store=store)
        self.addCleanup(restored.relay.close)
        self.assertTrue(restored.records()[0]['enabled'])
        self.assertTrue(restored.records()[0]['snapshots'])
        self.assertTrue(restored.servers('pi'))
        store.switch(opted_out.id)
        self.assertFalse(restored.servers('pi'))
        self.assertFalse(restored.records()[0]['enabled'])
        store.create('Other', self.root)
        self.assertTrue(restored.servers('pi'))
        self.assertFalse(restored.records()[0]['snapshots'])

    def test_legacy_global_disable_is_respected_until_enabled_for_a_session(self):
        path = self.state / 'connectors.json'
        path.write_text(json.dumps(dict(demo=dict(name='demo', url=self.mcp.url, enabled=False, status='verified'))))
        self.assertFalse(self.current()['connectors'][0]['enabled'])
        self.manage('enable')
        self.assertTrue(self.current()['connectors'][0]['enabled'])
        other = self.runtime.store.create('Other', self.root)
        self.assertFalse(self.runtime.connectors.servers('pi', other.id))

    def test_revoked_token_still_requires_authentication(self):
        url = self.mcp.url + '/auth'
        self.register(url=url)
        self.auth('token', url=url, token='test-key')
        library = self.runtime.connectors
        ref = library._load()['demo']['credential']
        library.credentials.save(ref, dict(resource=url, access_token='revoked'))
        with self.assertRaises(HTTPError):
            self.invoke('hello')
        self.assertEqual(self.current()['connectors'][0]['status'], 'auth-required')
        self.assertFalse(library.servers('codex'))
