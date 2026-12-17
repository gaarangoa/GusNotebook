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
        self.assertEqual(connectors.Connectors(self.state / 'connectors.json').records(), self.current()['connectors'])
        self.client.post('/api/settings', json={'pi_model': 'small'})
        pi_file = self.state / 'pi' / 'mcp.json'
        pi_file.parent.mkdir(exist_ok=True)
        pi_file.write_text('{"mcpServers":{"other":{"enabled":false}}}')
        with self.app.app_context():
            codex = terminals.command_for('codex')
            self.assertIn('mcp_servers.gusnb_demo.url=' + json.dumps(endpoint), codex)
            claude = terminals.command_for('claude')
            self.assertEqual(json.loads(claude[claude.index('--mcp-config') + 1])['mcpServers']['gusnb_demo'],
                             {'type':'http', 'url':endpoint})
            pi = terminals.command_for('pi')
            self.assertNotIn('--no-mcp', pi)
            self.assertIn('builtin:mcp', pi)
            self.assertIn('builtin:tool-search', pi)
            self.assertIn('tool_search', pi[pi.index('--tools') + 1])
            self.assertEqual(json.loads(pi_file.read_text())['mcpServers']['gusnb_demo'],
                             {'url':endpoint, 'exposure':'deferred', 'description':'demo'})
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
                self.assertIn(variable, str(config))
                self.assertNotIn('test-key', str(config))
            self.assertNotIn('test-key', str(self.current()))
            self.assertNotIn('test-key', (self.state / 'connectors.json').read_text())

    def test_stdio_is_argv_only_and_never_executed_by_setup(self):
        marker = self.root / 'not-run'
        args = ['touch', str(marker)]
        self.assertEqual(self.register(stdio=args)['status'], 'registered')
        for provider in ['pi', 'codex', 'claude']:
            config = self.runtime.connectors.servers(provider)['gusnb_demo']
            self.assertEqual(config['command'], 'touch')
            self.assertEqual(config['args'], args[1:])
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
        self.assertFalse(library.environment())
        self.assertEqual(self.auth('token', url=url, token='test-key').status_code, 200)
        self.assertEqual(self.current()['connectors'][0]['auth'], 'token')
        credential, = (self.state / 'connector-credentials').iterdir()
        self.assertEqual(credential.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('test-key', str(self.current()) + str(library.environment()))
        self.assertNotIn('test-key', (self.state / 'connectors.json').read_text())
        self.assertNotIn('test-key', (self.state / 'pi/mcp.json').read_text())
        for kind in ('codex', 'claude', 'pi'):
            config = library.servers(kind)['gusnb_demo']
            self.assertNotIn('test-key', str(config))
            self.assertIn(next(iter(library.environment())), str(config))
        request = Request(config['url'], json.dumps(dict(jsonrpc='2.0', id=1, method='tools/list')).encode())
        with self.assertRaises(HTTPError):
            urlopen(request)
        request.add_header('Authorization', 'Bearer ' + next(iter(library.environment().values())))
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
        lib = connectors.Connectors(self.state / 'connectors.json')
        self.addCleanup(lib.relay.close)
        self.assertEqual(lib.records(), self.current()['connectors'])
        self.assertTrue(lib.servers('pi'))
        self.assertNotEqual(lib.environment(), self.runtime.connectors.environment())
        self.assertEqual(self.manage('disable').status_code, 200)
        self.assertFalse(lib.environment())
        self.assertFalse(lib.servers('claude'))
        self.assertEqual(self.manage('enable').status_code, 200)
        ref = lib._load()['demo']['credential']
        lib.credentials.save(ref, dict(resource=url, access_token='expired', expires_at=1))
        self.assertFalse(lib.servers('codex'))
        self.assertEqual(lib.records()[0]['status'], 'auth-required')
        self.assertFalse(lib.environment())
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
