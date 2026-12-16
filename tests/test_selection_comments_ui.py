"""A selection is sent only on submit. Use real browser, WebSocket and recording PTYs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import nbformat
from playwright.sync_api import expect, sync_playwright
from test_terminal_clipboard_ui import RECEIVER, eventually
from ui_server import authenticate_browser, launch_browser, rerun_isolated
from gusnotebook.terminals import focus_hook_file


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temp:
            for name in ('codex', 'test-shell'):
                command = Path(temp) / name
                command.write_text('#!' + sys.executable + '\n' + RECEIVER)
                command.chmod(0o755)
            os.environ['PATH'] = temp + os.pathsep + os.environ['PATH']
            os.environ['SHELL'] = str(Path(temp) / 'test-shell')
            rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    work = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve() / 'work'
    report = work / 'Report.html'
    report.write_text('<!doctype html><html><body><h1>📈 Revenue</h1><p>Sales rose<br><b>by 10%</b>.</p></body></html>')
    markdown = work / 'Notes.md'
    passage = 'Gross **profit** is growing.\n\nSales are up in the second quarter.\n\nCosts are stable.\n'
    markdown.write_text('# Forecast\n\n' + passage)
    notebook = work / 'Analysis.ipynb'
    code = nbformat.v4.new_code_cell('rate = 10\nprint(rate, 10)', outputs=[
        nbformat.v4.new_output('stream', name='stdout', text='Annual totals')])
    nbformat.write(nbformat.v4.new_notebook(cells=[code, nbformat.v4.new_markdown_cell('Check **numbers**')]), notebook)
    received = work / 'codex-input'
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={'width': 1440, 'height': 960})
        page.set_default_timeout(6000)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted')
        session = page.evaluate('currentSession')
        headers = {'X-Session-Id': session, 'X-Terminal-Id': 'comment-test-agent'}
        page.evaluate("rememberAgentKind('codex')")
        page.evaluate("openTerminal(null, 'shell').then(() => true)")
        expect(page.locator('.term-host.on .xterm-rows')).to_contain_text('CLIPBOARDWORD')
        button, field = page.locator('#comment-open'), page.locator('#comment-message')
        glow = page.locator('.comment-glow')

        def hook(turn, sent=None):
            # Run the same command as a provider without contacting a real agent.
            terminal = page.evaluate("terms.find(t => t.kind === 'codex').id")
            command = ['/bin/sh', focus_hook_file(stable=True)]
            payload = {'turn_id': turn}
            if sent:
                payload['prompt'] = sent.removeprefix('\x1b[200~').removesuffix('\x1b[201~\r')
            else:
                command.append('finish')
                payload['last_assistant_message'] = 'No changes required.'
            result = subprocess.run(command, input=json.dumps(payload), cwd=work, capture_output=True,
                env={**os.environ, 'NB_SESSION':session, 'NB_TERMINAL':terminal},
                text=True, timeout=10, check=True)
            if not sent:
                assert not result.stdout and not result.stderr

        def check_cell_outline(cell):
            expect(glow).to_have_count(1)
            actual, target = glow.bounding_box(), cell.bounding_box()
            for key in ('x', 'y', 'width', 'height'):
                assert abs(actual[key] - target[key]) < 2, (actual, target)

        def load(path):
            page.evaluate('path => openFile(path).then(() => true)', str(path))

        def select(node):
            node.evaluate("""node => {
              window.focus();
              const range = document.createRange();
              range.selectNodeContents(node);
              const selection = getSelection();
              selection.removeAllRanges();
              selection.addRange(range);
              node.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
            }""")
            expect(button).to_be_visible()

        def submit(message, quote, path, *, enter=False):
            start = received.stat().st_size if received.exists() else 0
            expect(glow).to_have_count(1)
            button.click()
            expect(field).to_be_focused()
            expect(glow).to_be_visible()
            expect(page.locator('#comment-quote')).to_contain_text(quote)
            expect(page.locator('#comment-send')).to_be_disabled()
            field.fill(message)
            if enter:
                field.press('Enter')
            else:
                page.locator('#comment-send').click()
            expect(field).to_be_hidden()
            eventually(lambda: received.exists() and received.read_bytes()[start:].endswith(b'\r'))
            sent = received.read_bytes()[start:].decode()
            assert sent.startswith('\x1b[200~') and sent.endswith('\x1b[201~\r'), sent
            assert sent.count('\x1b') == 2 and str(path) in sent and quote in sent, sent
            assert message.replace('\x1b', '') in sent
            assert not (work / 'test-shell-input').read_bytes()
            expect(glow).to_have_count(1)
            expect(glow).to_be_visible()
            return sent

        def check_outline():
            # Both endpoints are short. The middle paragraph determines the width.
            bounds = page.locator('#markdown-preview').evaluate("""root => {
              const paragraphs = root.querySelectorAll('p'), range = document.createRange();
              range.setStart(paragraphs[0].firstChild, 6);
              range.setEnd(paragraphs[2].firstChild, 5);
              const {y, height} = range.getBoundingClientRect();
              range.selectNodeContents(paragraphs[1]);
              const {x, width} = range.getBoundingClientRect();
              return {x, y, width, height};
            }""")
            expect(glow).to_have_count(1)
            expect(glow).to_have_css('background-color', 'rgba(0, 0, 0, 0)')
            expect(glow).to_have_css('outline-style', 'solid')
            expect(glow).to_have_css('outline-width', '1px')
            assert glow.evaluate("""el => el.getAnimations()[0].effect.getKeyframes()
                .map(frame => Number(frame.opacity))""") == [0, 1]
            actual = glow.bounding_box()
            for key in ('x', 'y', 'width', 'height'):
                assert abs(actual[key] - bounds[key]) < 2, (actual, bounds)

        load(markdown)
        select(page.locator('#markdown-preview strong'))
        button.click()
        field.fill('Cancel me')
        field.press('Escape')
        expect(field).to_be_hidden()
        expect(glow).to_have_count(0)
        assert not received.exists()
        page.locator('#markdown-preview').evaluate("""root => {
          const paragraphs = root.querySelectorAll('p');
          getSelection().setBaseAndExtent(paragraphs[2].firstChild, 5, paragraphs[0].firstChild, 6);
        }""")
        expect(button).to_be_visible()
        check_outline()
        submit('Explain the trend.\nUse 2025 numbers.', 'profit', markdown, enter=True)
        check_outline()
        page.evaluate("focusTerm(terms[0].id)")
        expect(glow).to_be_visible()
        markdown.write_text('# Revised forecast\n\n' + passage)
        page.evaluate('reloadTextFromDisk(activeTab(), true)')
        expect(glow).to_be_visible()
        markdown.write_text('# Revised forecast\n\n' + passage.replace('profit', 'margin'))
        page.evaluate('reloadTextFromDisk(activeTab(), true)')
        expect(glow).to_be_hidden()
        page.click('#markdown-source-button')
        page.locator('#text-editor').evaluate("""el => {
          el.focus(); const at = el.value.indexOf('margin'); el.setSelectionRange(at, el.value.length);
        }""")
        sent = submit('Explain \x1b[201~ this', 'margin', markdown)
        assert 'line 3' in sent
        hook('answer', sent)
        hook('earlier')
        expect(page.get_by_role('button', name='Dismiss highlight')).to_be_visible()
        hook('answer')
        expect(glow).to_have_count(0)
        assert page.evaluate('terms.length') == 2

        load(notebook)
        page.wait_for_function('cmViews.size === 1')
        page.evaluate("""id => {
          const view = cmViews.get(id);
          view.focus(); view.dispatch({selection:{anchor:7,head:view.state.doc.length}});
        }""", code.id)
        sent = submit('Update the rate.', '10', notebook)
        assert code.id in sent and 'line 1, column 8' in sent
        check_cell_outline(page.locator('#cell-' + code.id))
        # The whole cell is marked, so a change outside the quote also resolves it.
        response = page.context.request.patch(url + 'api/cells/' + code.id, headers=headers,
            params={'notebook':str(notebook)}, data={'source':'new_rate = 10\nprint(rate, 10)', 'undoable':True})
        assert response.ok, response.text()
        expect(glow).to_be_hidden()
        select(page.locator('.cell .md-rendered strong'))
        submit('Add a citation.', 'numbers', notebook)
        check_cell_outline(page.locator('.cell[data-type="markdown"]'))
        page.get_by_role('button', name='Dismiss highlight').click()
        select(page.locator('.cell .output-area .stream').first)
        sent = submit('What does this mean?', 'Annual totals', notebook)
        assert 'output' in sent and code.id in sent
        check_cell_outline(page.locator('#cell-' + code.id))
        hook('output', sent)
        load(report)
        expect(glow).to_be_hidden()
        html = page.frame_locator('#html-preview-frame')
        select(html.locator('p'))
        expect(glow).to_have_count(1)
        assert glow.bounding_box()['height'] > html.locator('p b').bounding_box()['height']
        button.click()
        field.press('Escape')
        expect(glow).to_have_count(0)
        select(html.locator('p b'))
        sent = submit('Correct this growth rate.', 'by 10%', report)
        assert 'b:nth-of-type(1)' in sent
        hook('report', sent)
        hook('output')
        expect(page.get_by_role('button', name='Dismiss highlight')).to_be_visible()
        assert not page.evaluate('activeTab().dirty')
        page.wait_for_function("async () => (await api('/api/here')).selected_text === 'by 10%'")
        focus = page.evaluate("api('/api/here')")
        assert focus['selected_html'] == 'by 10%'
        response = page.context.request.patch(url + 'api/markup-selection', headers=headers,
            data={'selection_id':focus['selection_id'], 'replacement':'by 12%'})
        assert response.ok, response.text()
        expect(html.locator('p b')).to_have_text('by 12%')
        expect(glow).to_be_hidden()
        assert 'comment-glow' not in report.read_text()
        page.evaluate('path => switchTab(path)', str(notebook))
        expect(glow).to_have_count(0)
        assert not errors, errors
        browser.close()
        print('PASS: selection comments, PTY delivery, cancellation, agent edits, tab isolation and dismissal')


if __name__ == '__main__':
    main()
