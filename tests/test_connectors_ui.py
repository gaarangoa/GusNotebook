"""Drive the real chat PTY, CLI, approval UI and MCP handshake without a model."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright
from test_connectors import serve
from ui_server import authenticate_browser, launch_browser, rerun_isolated


AGENT = r'''
import json, os, re, subprocess, sys, tty
from pathlib import Path
tty.setraw(0)
Path('launch.json').write_text(json.dumps(sys.argv))
if any(arg.startswith('mcp_servers.gusnb_research.url=') for arg in sys.argv):
    from urllib.request import Request, urlopen
    config = {arg.split('=',1)[0].split('.')[-1]:json.loads(arg.split('=',1)[1])
              for arg in sys.argv if arg.startswith('mcp_servers.gusnb_research.')}
    call = dict(jsonrpc='2.0', id=1, method='tools/call',
                params=dict(name='get_samples', arguments={'studyId':'demo-study','gene':'TP53'}))
    headers = {'Authorization':'Bearer ' + os.environ[config['bearer_token_env_var']]}
    with urlopen(Request(config['url'], json.dumps(call).encode(), headers)) as response:
        response.read()
os.write(1, b'\x1b[?2004hReady\r\n')
data = b''
while True:
    data += os.read(0, 8192)
    if b'\r' not in data: continue
    text = data.decode(errors='replace')
    data = b''
    Path('agent-request.txt').write_text(text)
    match = re.search(r'gusnb connector propose (\w+) NAME', text)
    if not match: continue
    endpoint = re.search(r'http://127.0.0.1:\d+', text)[0] + '/mcp'
    subprocess.run([sys.executable, '-m', 'gusnotebook.cli', 'connector', 'propose',
                    match[1], 'research', endpoint], check=True)
'''


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temp:
            codex = Path(temp) / 'codex'
            codex.write_text('#!' + sys.executable + '\n' + AGENT)
            codex.chmod(0o755)
            (Path(temp) / 'uv').symlink_to(shutil.which('uv') or '/usr/bin/false')
            (Path(temp) / 'config.toml').write_text('[mcp_servers.docs]\nurl = "https://private.example"\n')
            os.environ.update(PATH=temp + os.pathsep + os.environ['PATH'], CODEX_HOME=temp,
                              CLAUDE_CONFIG_DIR=temp, PI_CODING_AGENT_DIR=temp,
                              GUSNOTEBOOK_UV=str(Path(temp) / 'uv'), SHELL='/bin/sh')
            rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    work = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']) / 'work'
    mcp = serve()
    try:
        with sync_playwright() as pw:
            browser = launch_browser(pw)
            page = browser.new_page(viewport={'width':1360,'height':800})
            authenticate_browser(page.context, url)
            page.set_default_timeout(7000)
            errors = []
            page.on('pageerror', lambda err: errors.append(str(err)))
            page.goto(url, wait_until='domcontentloaded')
            page.wait_for_function('booted && fileState.path')
            page.click('#sidebar-connectors')
            expect(page.locator('#connector-list')).to_contain_text('No connectors yet')
            expect(page.locator('#connector-list')).not_to_contain_text('Configured separately')
            expect(page.locator('#connector-list')).not_to_contain_text('docs')
            expect(page.locator('#connector-list')).not_to_contain_text('private.example')
            # Neither direct registration nor authentication should start an agent.
            for name in ('auth', 'oauth'):
                page.click('#connector-new')
                page.fill('#connector-source', mcp.url + '/' + name)
                page.fill('#connector-name', name)
                page.click('#connector-send')
                row = page.locator(f'.connector-item[data-name="{name}"]')
                expect(row).to_contain_text('Sign-in needed')
                if name == 'auth':
                    row.locator('[data-action=token]').click()
                    token = row.locator('input[type=password]')
                    token.fill('wrong')
                    token.press('Enter')
                    expect(page.locator('#connector-error')).to_contain_text('rejected')
                    expect(token).to_have_value('')
                    token.fill('test-key')
                    token.press('Enter')
                    expect(row).to_contain_text('Connected · Token')
                    expect(page.locator('body')).not_to_contain_text('test-key')
                else:
                    page.screenshot(path='/tmp/GusNotebook-connectors-signin.png')
                    row.locator('[data-action=signin]').click()
                    expect(row).to_contain_text('Connected · OAuth')
                    page.screenshot(path='/tmp/GusNotebook-connectors-connected.png')
                assert page.evaluate('!terms.length')
            page.set_viewport_size({'width':375, 'height':780})
            page.click('#sidebar-connectors')
            for name in ('oauth', 'auth'):
                row = page.locator(f'.connector-item[data-name="{name}"]')
                row.locator('[data-action=disconnect]').click()
                page.click('#ask-ok')
                expect(row).to_contain_text('Sign-in needed')
                row.locator('[data-action=remove]').click()
                page.click('#ask-ok')
                expect(row).to_have_count(0)
            page.set_viewport_size({'width':1360, 'height':800})
            mcp.requests.clear()
            page.click('#connector-new')
            page.fill('#connector-source', 'https://example.com/setup?token=secret')
            page.select_option('#connector-agent', 'new:codex')
            page.click('#connector-send')
            expect(page.locator('#connector-error')).to_be_visible()
            assert page.evaluate('!terms.length')
            page.fill('#connector-source', mcp.url + '/docs')
            page.click('#connector-send')
            confirm = page.locator('.term-host.on .connector-review [data-action=approve]')
            expect(confirm).to_be_visible()
            expect(page.locator('.chat-user')).to_contain_text(mcp.url + '/docs')
            expect(page.locator('.chat-user summary')).to_have_text('Setup instructions')
            expect(page.locator('.chat-user details')).not_to_have_attribute('open', '')
            expect(page.locator('.connector-review code')).to_have_text(mcp.url + '/mcp')
            assert not mcp.requests
            page.screenshot(path='/tmp/GusNotebook-connectors-review.png')
            request = (work / 'agent-request.txt').read_text()
            assert 'gusnb connector propose' in request and 'token=secret' not in request
            page.click('#new-terminal')
            expect(confirm).to_be_hidden()
            page.click('.connector-pending')
            expect(confirm).to_be_visible()
            page.reload(wait_until='domcontentloaded')
            expect(confirm).to_be_visible()
            draft = page.locator('.term-host.on .terminal-draft')
            draft.fill('Keep this draft')
            page.mouse.move(600,200)
            confirm.click()
            expect(page.locator('.connector-result')).to_contain_text('research registered')
            expect(page.locator('.connector-item')).to_contain_text('Verified')
            expect(page.locator('#connector-list')).not_to_contain_text('docs')
            expect(draft).to_have_value('Keep this draft')
            assert mcp.requests == [('/mcp', method, None) for method in ('initialize', 'notifications/initialized', 'tools/list')]
            page.click('.connector-item summary')
            expect(page.get_by_label('Use in this session', exact=True)).to_be_checked()
            expect(page.locator('[data-results]')).not_to_be_checked()
            page.click('#connector-new')
            page.fill('#connector-source','https://example.com/mcp')
            page.screenshot(path='/tmp/GusNotebook-connectors.png')
            page.click('#connector-cancel')
            page.click('[data-results]')
            page.click('#ask-ok')
            page.wait_for_function("document.querySelector('[data-results]:enabled:checked')")
            page.click('#new-chat')
            page.click('#agent-menu [data-kind=codex][data-action=new]')
            page.wait_for_function('terms.length === 3 && findTerm(activeTerm).ws.readyState === 1')
            expect(page.locator('.term-host.on .xterm-rows')).to_contain_text('Ready')
            args = json.loads((work / 'launch.json').read_text())
            assert 'mcp_servers.gusnb_research.url="http://127.0.0.1:' in ' '.join(args)
            assert mcp.url + '/mcp' not in ' '.join(args)
            page.click('.connector-item [data-action=history]')
            expect(page.locator('#timeline-detail')).to_contain_text('demo-study')
            page.screenshot(path='/tmp/GusNotebook-retrieval.png')
            page.click('[data-save-result]')
            expect(page.locator('#catalog-destination')).to_have_value('@session')
            expect(page.locator('#catalog-preview')).to_contain_text(str(work.resolve() / 'data/raw'))
            page.click('#catalog-new')
            data_folder = work / 'catalog' / 'data'
            data_folder.mkdir(parents=True)
            page.fill('#catalog-path', str(data_folder))
            page.click('#catalog-apply')
            expect(page.locator('#catalog-save')).to_be_enabled()
            page.fill('#catalog-filename', 'raw/research.json')
            page.screenshot(path='/tmp/GusNotebook-data-export.png')
            page.click('#catalog-save')
            expect(page.locator('#catalog-back')).not_to_be_visible()
            assert 'Hello from the connector' in (data_folder / 'raw/research.json').read_text()
            page.click('[data-save-result]')
            page.select_option('#catalog-destination', label='data')
            page.fill('#catalog-filename', 'raw/research.json')
            page.click('#catalog-save')
            expect(page.locator('#catalog-error')).to_contain_text('already exists')
            page.keyboard.press('Escape')
            page.click('[data-import-result]')
            page.wait_for_function("cells.some(c => c.source.startsWith('# Saved MCP result'))")
            page.screenshot(path='/tmp/GusNotebook-import.png')
            # Use synchronous cell runs and the same HTML snapshot builder as Copy.
            entry = page.evaluate("cells.find(c => c.source.startsWith('# Saved MCP result'))")
            variable = next(line.split()[0] for line in entry['source'].splitlines() if '= json.loads' in line)
            http = page.context.request
            headers = {'X-Session-Id':page.evaluate('currentSession')}
            assert http.post(url + 'api/cells/' + entry['id'] + '/run', headers=headers, data={}).ok
            final = http.post(url + 'api/cells', headers=headers, data={'source':f"len({variable}['content'])"}).json()
            assert http.post(url + 'api/cells/' + final['id'] + '/run', headers=headers, data={}).ok
            exported = page.evaluate("""async id => {
              const c = (await api('/api/notebook')).cells.find(c => c.id === id);
              const history = (await api('/api/cells/' + id + '/history')).events;
              return provenanceHtml(c, {mime:'text/plain', source:'1'}, {history}).html;
            }""", final['id'])
            assert 'data-gusnb-sources' in exported and 'demo-study' in exported
            assert 'Hello from the connector' not in exported
            report = browser.new_page()
            report.set_content(exported)
            report.click('details[data-gusnb-sources] summary')
            expect(report.locator('[data-gusnb-sources]')).to_contain_text(entry['id'])
            report.close()
            # An agent can export the same saved result without contacting the MCP server again.
            retrieval = page.evaluate("(async () => (await api('/api/connectors/activity')).events[0].id)()")
            destination = subprocess.check_output(
                [sys.executable, '-m', 'gusnotebook.cli', 'data', 'save', retrieval], text=True).strip()
            assert Path(destination).parent == work.resolve() / 'data/raw'
            assert Path(destination).read_bytes() == (data_folder / 'raw/research.json').read_bytes()
            page.click('#sidebar-data')
            panel = page.locator('#catalog-panel-list')
            panel.get_by_label('Expand data', exact=True).click()
            panel.get_by_label('Expand raw').click()
            panel.get_by_text('research.json').click()
            expect(page.locator('#catalog-info')).to_contain_text('demo-study')
            page.click('#catalog-insert')
            page.wait_for_function("cells.some(c => c.source.includes('/raw/research.json') && c.source.includes('sha256'))")
            page.set_viewport_size({'width':375, 'height':780})
            page.click('#sidebar-connectors')
            expect(page.locator('.connector-item')).to_be_visible()
            page.click('.connector-item summary')
            if not page.locator('[data-action=disable]').is_visible():
                page.click('.connector-item summary')
            page.click('[data-action=disable]')
            expect(page.locator('.connector-item')).to_contain_text('Disabled')
            page.click('[data-action=enable]')
            expect(page.locator('.connector-item')).to_contain_text('Verified')
            page.click('[data-action=remove]')
            page.click('#ask-ok')
            expect(page.locator('.connector-item')).to_have_count(0)
            expect(page.locator('#connector-list')).to_contain_text('No connectors yet')
            page.click('#connector-new')
            page.fill('#connector-source', mcp.url + '/docs')
            page.select_option('#connector-agent', page.evaluate('activeTerm'))
            page.click('#connector-send')
            expect(confirm).to_be_visible()
            assert page.evaluate('terms.length') == 3
            page.click('.term-host.on .connector-review [data-action=cancel]')
            expect(confirm).to_be_hidden()
            assert mcp.requests == [('/mcp', method, None) for method in
                                    ('initialize', 'notifications/initialized', 'tools/list', 'tools/call')]
            assert not errors, errors
            browser.close()
            print('PASS: MCP setup, chat-scoped approval, reconnect, new launch and mobile management')
    finally:
        mcp.shutdown()
        mcp.server_close()


if __name__ == '__main__':
    main()
