"""Run directly with the Pi CLI installed. Only a loopback model stub is used."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import threading

import nbformat
from playwright.sync_api import expect, sync_playwright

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
        for delta, stop in [({'role': 'assistant', 'content': answer}, None), ({}, 'stop')]:
            chunk = dict(id='chatcmpl-test', object='chat.completion.chunk', created=1700000000,
                         model=body['model'], choices=[dict(index=0, delta=delta, finish_reason=stop)])
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


def main():
    rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    root = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve()
    notebook = root / 'work' / 'review.ipynb'
    nbformat.write(nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell('measurements = [5, 8]')]), notebook)
    with HTTPServer(('127.0.0.1', 0), ModelServer) as server, sync_playwright() as playwright:
        server.prompts = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = launch_browser(playwright)
        page = browser.new_page()
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && skillList.length')
        page.select_option('#agent-kind', 'pi')
        page.get_by_role('button', name='New agent session in the directory shown in Files').click()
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
        expect(page.locator('#agent-kind')).to_have_value('pi')
        page.evaluate('path => openFile(path)', str(notebook))
        page.wait_for_function('cells.length === 1')
        page.evaluate("""api('/api/focus' + nbq(), {method:'POST', body:JSON.stringify({cell_id:cells[0].id})})""")
        # The initial request must submit on a cold launch, before any keystroke.
        for number in (1, 2):
            if number == 2:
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
            expect(page.locator('#terminal-stack')).to_contain_text(f'Local answer {number}', timeout=12000)
            body = server.prompts[-1]
            assert body['model'] == 'qwen:7b'
            system = body['messages'][0]['content']
            assert 'Use metric units.' in system and 'measurements = [5, 8]' in system
            assert ('d3-visualization' in system) == (number == 1)
            assert 'html-slide-deck' in system
            if number == 2:
                assert 'GusNotebook selection' in json.dumps(body['messages'])
                # No cell changes. Pi's settled hook must clear the mark before
                # the compatibility timeout for terminals without hooks.
                expect(page.locator('.comment-glow')).to_have_count(0, timeout=4000)
        row, = page.evaluate("api('/api/agent-sessions?provider=pi').then(r => r.sessions)")
        assert row['title'] == 'Review 1' and row['running']
        page.evaluate("closeTerminal(terms[0].id)")
        page.evaluate("row => openTerminal(row.cwd, 'pi', null, row.id).then(() => true)", row)
        page.evaluate("sendPromptToAgent('Continue').then(() => true)")
        expect(page.locator('#terminal-stack')).to_contain_text('Local answer 3', timeout=12000)
        assert 'Local answer 1' in json.dumps(server.prompts[-1]['messages'])
        page.evaluate("closeTerminal(terms[0].id)")
        browser.close()
        server.shutdown()
    print('PASS: Pi discovery, first submission, focused cell, live skills and session resume')


if __name__ == '__main__':
    main()
