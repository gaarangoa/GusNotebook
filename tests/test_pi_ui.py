"""Run directly with the Pi CLI installed. Only a loopback model stub is used."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading

import nbformat
from playwright.sync_api import expect, sync_playwright

from test_connectors import serve
from test_terminal_clipboard_ui import RECEIVER, eventually
from ui_server import authenticate_browser, launch_browser, rerun_isolated


class ModelServer(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/v1/models' or self.headers.get('Authorization') != 'Bearer fake-key':
            self.send_error(401)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"data":[{"id":"qwen:7b"},{"id":"local/model:8b"}]}')

    def do_POST(self):
        if self.path != '/v1/chat/completions' or self.headers.get('Authorization') != 'Bearer fake-key':
            self.send_error(401)
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.prompts.append(body)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        answer = f'Local answer {len(self.server.prompts)}'
        parts = ['Local ', 'answer 1'] if len(self.server.prompts) == 1 else [answer]
        events = [(dict(role='assistant', content=part), None) for part in parts] + [({}, 'stop')]
        last = body['messages'][-1]
        if 'Find the research connector' in str(body['messages']) and len(self.server.prompts) in (8, 9):
            find = len(self.server.prompts) == 8
            tool = dict(name='tool_search' if find else 'mcp__gusnb_demo__hello',
                        arguments=json.dumps({'query':'hello'} if find else {}))
            call = dict(index=0, id='call_mcp_' + str(len(self.server.prompts)), type='function', function=tool)
            events = [(dict(role='assistant', tool_calls=[call]), None), ({}, 'tool_calls')]
        elif last['role'] == 'tool':
            self.server.release_tool.wait(12)
        elif 'Read the progress fixture' in str(last['content']):
            read = dict(name='read', arguments=json.dumps(dict(path='progress.txt')))
            call = dict(index=0, id='call_read', type='function', function=read)
            events = [(dict(role='assistant', tool_calls=[call]), None), ({}, 'tool_calls')]
        for delta, stop in events:
            chunk = dict(id='chatcmpl-test', object='chat.completion.chunk', created=1700000000,
                         model=body['model'], choices=[dict(index=0, delta=delta, finish_reason=stop)])
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
            if delta.get('content') == 'Local ':
                self.wfile.flush()
                self.server.release_reply.wait(10)
        self.wfile.write(b'data: [DONE]\n\n')


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temp:
            codex = Path(temp) / 'codex'
            codex.write_text('#!' + sys.executable + '\n' + RECEIVER)
            codex.chmod(0o755)
            (Path(temp) / 'uv').symlink_to(shutil.which('uv') or '/usr/bin/false')
            os.environ.update(PATH=temp + os.pathsep + os.environ['PATH'], CODEX_HOME=temp,
                              GUSNOTEBOOK_UV=str(Path(temp) / 'uv'))
            rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    root = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve()
    notebook = root / 'work' / 'review.ipynb'
    samples = root / 'work' / 'samples.csv'
    samples.write_text('id,value\nSENSITIVE_RECORD,42\n')
    nbformat.write(nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('measurements = [5, 8]')]), notebook)
    with HTTPServer(('127.0.0.1', 0), ModelServer) as server, sync_playwright() as playwright:
        server.prompts = []
        server.release_reply = threading.Event()
        server.release_tool = threading.Event()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = launch_browser(playwright)
        page = browser.new_page()
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && skillList.length')
        page.click('#new-chat')
        assert page.evaluate('terms.length') == 0
        expect(page.locator('#settings-pi')).to_be_hidden()
        page.click('#agent-menu [data-action=new][data-kind=pi]')
        expect(page.locator('#settings-pi')).to_be_visible()
        page.fill('#set-pi-url', f'http://127.0.0.1:{server.server_port}/v1')
        page.fill('#set-pi-key', 'fake-key')
        page.click('#pi-find')
        page.select_option('#pi-model-list', 'qwen:7b')
        page.click('#settings-agents-tab')
        page.fill('#set-claude', 'Use metric units.')
        page.click('#settings-save')
        expect(page.locator('#settings-back')).to_be_hidden()
        page.reload()
        page.wait_for_function('booted && skillList.length')
        expect(page.locator('#agent-pane .terminal-draft')).to_have_count(0)
        assert page.evaluate('terms.length') == 0
        page.evaluate('path => openFile(path)', str(notebook))
        page.wait_for_function('cells.length === 1')
        page.evaluate("""api('/api/focus' + nbq(), {method:'POST', body:JSON.stringify({cell_id:cells[0].id})})""")
        # The initial request must submit on a cold launch, before any keystroke.
        replies = page.locator('.term-host.on .chat-reply')
        for number in (1, 2):
            if number == 2:
                page.click('#nb-data')
                page.get_by_label('Select samples.csv', exact=True).check()
                page.click('#inputs-save')
                expect(page.locator('#nb-data b')).to_have_text('1')
                page.click('#sidebar-skills')
                with page.expect_response(lambda r: '/api/sessions/' in r.url and r.request.method == 'POST'):
                    page.get_by_role('checkbox', name='d3-visualization').uncheck()
                page.evaluate("""() => {
                    const view = cmViews.get(cells[0].id);
                    view.focus();
                    view.dispatch({selection:{anchor:0, head:12}});
                }""")
                page.click('#comment-open')
                page.fill('#comment-message', 'Review 2')
                page.click('#comment-send')
                expect(page.locator('.comment-glow')).to_be_visible()
            else:
                page.evaluate("sendPromptToAgent('Review 1').then(() => true)")
                try:
                    expect(replies.first.locator('.chat-body')).to_have_text('Local', timeout=9000)
                    page.evaluate("window.firstReply = document.querySelector('.chat-reply')")
                finally:
                    server.release_reply.set()
            expect(page.locator('#terminal-stack')).to_contain_text(f'Local answer {number}', timeout=12000)
            expect(replies.last).to_contain_text(f'Local answer {number}', timeout=12000)
            expect(replies).to_have_count(number)
            assert page.evaluate("firstReply === document.querySelector('.chat-reply')")
            body = server.prompts[-1]
            assert body['model'] == 'qwen:7b'
            system = body['messages'][0]['content']
            assert 'Use metric units.' in system and 'measurements = [5, 8]' in system
            assert ('d3-visualization' in system) == (number == 1)
            assert 'html-slide-deck' in system
            assert (str(samples) in system) == (number == 2)
            assert 'SENSITIVE_RECORD' not in system
            if number == 2:
                assert 'GusNotebook selection' in json.dumps(body['messages'])
                # No cell changes. Pi's settled hook must clear the mark before
                # the compatibility timeout for terminals without hooks.
                expect(page.locator('.comment-glow')).to_have_count(0, timeout=4000)
        page.click('#nb-data')
        page.click('#inputs-clear')
        page.click('#inputs-save')
        expect(page.locator('#nb-data b')).to_be_hidden()
        row, = page.evaluate("api('/api/agent-sessions?provider=pi').then(r => r.sessions)")
        assert row['title'] == 'Review 1' and row['running']
        page.evaluate("closeTerminal(terms[0].id)")
        page.evaluate("row => openTerminal(row.cwd, 'pi', null, row.id).then(() => true)", row)
        draft = page.locator('.term-host.on .terminal-draft')
        expect(replies).to_have_count(2)
        draft.fill('Continue')
        draft.press('Enter')
        expect(draft).to_have_value('')
        expect(page.locator('#terminal-stack')).to_contain_text('Local answer 3', timeout=12000)
        expect(replies.last).to_contain_text('Local answer 3', timeout=12000)
        expect(replies).to_have_count(3)
        assert 'Local answer 1' in json.dumps(server.prompts[-1]['messages'])
        assert str(samples) not in server.prompts[-1]['messages'][0]['content']
        # Pi handles these locally. Chat shows the report and the interactive
        # chooser without switching views or creating a new model request.
        rows = page.locator('.term-host.on .xterm-rows')
        panel = page.locator('.term-host.on .agent-command-panel')
        draft.fill('/ses')
        page.locator('.term-host.on .agent-commands').get_by_text('/session', exact=True).click()
        expect(draft).to_have_value('/session ')
        draft.press('Enter')
        expect(panel).to_contain_text('Tokens')
        expect(rows).to_be_hidden()
        panel.get_by_role('button', name='Close command').click()
        draft.fill('/model')
        draft.press('Enter')
        expect(panel).to_contain_text('Enter to select')
        expect(panel.locator('.command-choice[aria-pressed=true]')).to_contain_text('qwen:7b')
        expect(rows).to_be_hidden()
        draft.press_sequentially('qwe')
        expect(panel).to_contain_text('> qwe')
        draft.press('Enter')
        expect(panel).to_be_hidden()
        expect(draft).to_have_value('')
        expect(draft).to_be_focused()
        expect(rows).to_be_hidden()
        expect(page.locator('.term-host.on .chat-user')).to_have_count(3)
        assert len(server.prompts) == 3
        page.evaluate("closeTerminal(terms[0].id)")

        # A recording Codex PTY and the real Pi extension. Check what the
        # model actually receives, including a second pass through native history.
        page.click('#new-chat')
        page.click('#agent-menu [data-action=new][data-kind=codex]')
        expect(rows).to_contain_text('CLIPBOARDWORD')
        source = page.evaluate('activeTerm')
        headers = {'X-Session-Id': page.evaluate('currentSession'), 'X-Terminal-Id': source}
        for payload in [dict(prompt='Use the July measurements', turn_id='prior'),
                        dict(finished=True, turn_id='prior', answer='I updated analysis.py. ' + 'x' * 8000 + ' Next step is a chart.')]:
            assert page.context.request.post(url + 'api/prompt', headers=headers, data=payload).ok
        expect(replies.last).to_contain_text('Next step is a chart.')
        page.click('#new-chat')
        page.click('#agent-menu [data-action=continue][data-kind=pi]')
        assert page.evaluate('activeTerm') == source
        draft.fill('Make the chart')
        draft.press('Enter')
        expect(replies.last).to_contain_text('Local answer 4', timeout=15000)
        request = json.dumps(server.prompts[-1]['messages'][-1]['content'])
        assert 'Make the chart' in request and 'Use the July measurements' in request, request[:500]
        assert 'analysis.py' in request and 'Next step is a chart.' in request
        assert len(request) < 4500 and 'CLIPBOARDWORD' not in request
        page.reload()
        expect(replies.first).to_have_attribute('aria-label', 'Codex')
        expect(replies.last).to_contain_text('Local answer 4')
        expect(page.locator('.term-host.on .chat-user').last).to_have_text('Make the chart')
        page.click('#agent-history-button')
        saved = page.locator('.agent-history-row').filter(has_text='Make the chart')
        expect(saved.locator('strong')).to_have_text('Make the chart')
        saved.get_by_role('button', name='History').click()
        preview = page.locator('#agent-history-messages')
        expect(preview).to_contain_text('Use the July measurements')
        expect(preview).not_to_contain_text('GusNotebook handoff')
        page.get_by_role('button', name='Close agent sessions').click()
        page.click('#window-switcher')
        page.click('#window-menu [data-kind=codex]')
        page.click('#new-chat')
        page.click('#agent-menu [data-action=new][data-kind=pi]')
        expect(page.locator('.term-host.on')).to_have_attribute('data-kind', 'pi')
        draft.fill('Start independently')
        draft.press('Enter')
        expect(replies.last).to_contain_text('Local answer 5', timeout=15000)
        assert 'July measurements' not in json.dumps(server.prompts[-1]['messages'])
        assert 'analysis.py' not in json.dumps(server.prompts[-1]['messages'])

        # Hold the reply after a real Pi tool call to inspect the live row.
        (notebook.parent / 'progress.txt').write_text('Fixture contents')
        draft.fill('Read the progress fixture')
        draft.press('Enter')
        progress = page.locator('.term-host.on .chat-progress')
        try:
            expect(progress.locator('.chat-status')).to_have_text('Reading progress.txt', timeout=9000)
            expect(progress).not_to_contain_text('Fixture contents')
        finally:
            server.release_tool.set()
        expect(replies.last).to_contain_text('Local answer 7', timeout=12000)
        expect(progress).to_be_hidden()
        expect(page.locator('.term-host.on .chat-messages')).not_to_contain_text('Reading progress.txt')
        # A new Pi chat discovers a registered MCP server without receiving its tool schemas.
        mcp = serve()
        try:
            endpoint = mcp.url + '/auth'
            page.evaluate("""url => api('/api/connectors', {method:'POST',body:JSON.stringify({name:'demo',url})})""", endpoint)
            page.evaluate("""url => api('/api/connectors/demo/auth', {method:'POST',
                          body:JSON.stringify({action:'token',url,token:'test-key'})})""", endpoint)
            mcp.requests.clear()
            page.click('#new-chat')
            page.click('#agent-menu [data-action=new][data-kind=pi]')
            page.wait_for_function("activeAgentTerm()?.piReady && !activeAgentTerm().conversation.messages.length")
            eventually(lambda: any(method == 'tools/list' for _, method, _ in mcp.requests))
            draft.fill('Find the research connector')
            draft.press('Enter')
            expect(replies.last).to_contain_text('Local answer 10', timeout=12000)
            tools = [tool['function']['name'] for tool in server.prompts[7]['tools']]
            assert 'tool_search' in tools and 'mcp__gusnb_demo__hello' not in tools, tools
            assert 'gusnb_demo' in json.dumps(server.prompts[7]['messages'])
            assert 'mcp__gusnb_demo__hello' in json.dumps(server.prompts[8]['tools'])
            assert 'Hello from the connector' in json.dumps(server.prompts[9]['messages'])
            assert any(method == 'tools/call' and auth == 'Bearer test-key' for _, method, auth in mcp.requests)
            assert 'test-key' not in json.dumps(server.prompts)
        finally:
            mcp.shutdown()
            mcp.server_close()
        browser.close()
        server.shutdown()
    print('PASS: Pi discovery, first submission, focused cell, live skills, resume and the terminal message box')


if __name__ == '__main__':
    main()
