"""Phone-sized browsers use one web origin, a real shell and a recording agent PTY."""

import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from test_terminal_clipboard_ui import RECEIVER, eventually
from ui_server import authenticate_browser, isolated_server, launch_browser


def run(browser, device, url, work):
    options = {k: v for k, v in device.items() if k != 'default_browser_type'}
    page = browser.new_page(**options)
    page.set_default_timeout(8000)
    errors, outside = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    def one_port(route):
        if urlsplit(route.request.url).netloc != urlsplit(url).netloc:
            outside.append(route.request.url[:100])
            route.abort()
        else:
            route.continue_()
    page.route('http**://**', one_port)
    authenticate_browser(page.context, url)
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('booted')
    page.tap('#sidebar-files')
    page.locator('.file-row', has_text='Report.html').tap()
    expect(page.locator('#files')).not_to_be_visible()
    frame = page.frame_locator('#html-preview-frame')
    expect(frame.locator('h1')).to_have_text('Results')
    expect(frame.locator('body')).to_have_attribute('contenteditable', 'true')
    expect(frame.locator('h1')).to_have_css('color', 'rgb(11, 82, 101)')
    expect(frame.locator('#chart')).to_have_text('Ready')
    expect(frame.locator('#value')).to_have_text('64%')
    assert frame.locator('body').evaluate("async () => (await fetch('../private.json')).status") == 404
    assert frame.locator('body').evaluate("async () => (await fetch('escape.json')).status") == 404
    assert frame.locator('img').evaluate('img => img.naturalWidth') == 20
    assert frame.locator('body').evaluate('() => window.origin') == 'null'
    expect(page.locator('#html-preview-frame')).to_have_attribute('sandbox', 'allow-scripts')
    assert not outside, outside
    tools = page.get_by_role('button', name='Document tools', exact=True)
    panel = page.locator('#document-tools-panel')
    expect(panel).not_to_be_visible()
    tools.tap()
    expect(panel).to_be_visible()
    assert panel.evaluate('el => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= innerWidth')
    preview = page.locator('#html-preview-frame').bounding_box()
    page.touchscreen.tap(preview['x'] + preview['width'] / 2, preview['y'] + preview['height'] - 40)
    expect(panel).not_to_be_visible()
    frame.locator('h1').tap()
    frame.locator('h1').evaluate("node => { document.body.focus(); getSelection().selectAllChildren(node); }")
    page.keyboard.insert_text('Revised results')
    expect(frame.locator('h1')).to_have_text('Revised results')
    page.wait_for_function('activeTab().dirty')
    tools.tap()
    page.locator('#text-save').tap()
    expect(panel).not_to_be_visible()
    page.wait_for_function('!activeTab().dirty')
    saved = (work/'Report.html').read_text()
    assert 'Revised results' in saved and 'data-gusnb-original' not in saved and 'base64,' not in saved
    assert all(url in saved for url in ('chart.js', 'style.css', 'plot.svg'))
    page.tap('#toggle-terminal')
    page.tap('.chat-header #agent-history-button')
    expect(page.get_by_role('dialog', name='Agent sessions')).to_be_visible()
    page.get_by_role('button', name='Close agent sessions').tap()
    page.tap('#toggle-terminal')
    page.tap('#sidebar-terminal')
    expect(page.locator('#agent-pane')).to_be_visible()
    rows = page.locator('.term-host.on .xterm-rows')
    draft = page.locator('.term-host.on textarea.terminal-draft')
    send = page.locator('.term-host.on [type=submit]')
    page.wait_for_function('findTerm(activeTerm)?.ws.readyState === 1')
    shell_output = work/'shell-output'
    draft.tap()
    draft.fill("printf '%s' 'phone test' > shell-output")
    send.tap()
    eventually(lambda: shell_output.exists() and shell_output.read_text() == 'phone test')
    expect(draft).to_have_value('')
    expect(rows).to_be_visible()
    draft.fill('unsent shell draft')
    page.select_option('#agent-kind', 'codex')
    expect(page.locator('.term-host.on')).to_have_attribute('data-kind', 'shell')
    expect(draft).to_have_value('unsent shell draft')
    page.tap('#new-chat')
    expect(page.locator('.term-host.on')).to_have_attribute('data-kind', 'codex')
    expect(page.locator('#agent-kind')).to_have_value('codex')
    expect(page.locator('#new-chat')).to_be_in_viewport()
    expect(rows).to_contain_text('CLIPBOARDWORD')
    expect(draft).to_have_value('')
    prompt = 'Revisa el gráfico 👋\nKeep the headings.'
    draft.tap()
    draft.fill(prompt)
    send.tap()
    received = work/'codex-input'
    expected = b'\x1b[200~' + prompt.encode() + b'\x1b[201~\r'
    eventually(lambda: received.read_bytes() == expected)
    draft.fill('Second request')
    page.evaluate('findTerm(activeTerm).ws.close()')
    page.get_by_role('button', name='Reconnect').tap()
    expect(send).to_be_enabled()
    expect(draft).to_have_value('Second request')
    draft.press('Enter')
    expected += b'\x1b[200~Second request\x1b[201~\r'
    eventually(lambda: received.read_bytes() == expected)
    draft.tap()
    draft.fill('/mod')
    page.locator('.term-host.on .agent-commands').get_by_text('/model', exact=True).tap()
    expect(draft).to_have_value('')
    expected += b'\x1b[200~/model\x1b[201~\r'
    eventually(lambda: received.read_bytes() == expected)
    expect(rows).to_be_hidden()
    panel = page.locator('.term-host.on .agent-command-panel')
    def output(text):
        page.evaluate("text => new Promise(done => findTerm(activeTerm).term.write(text, done))", text)
    output('\x1b[2J\x1b[HSelect Model\r\n› 1. Fast\r\n  2. Careful\r\nenter select · esc back')
    panel.get_by_role('button', name='Careful').tap()
    expected += b'\x1b[B'
    eventually(lambda: received.read_bytes() == expected)
    output('\x1b[2J\x1b[HSelect Model\r\n  1. Fast\r\n› 2. Careful\r\nenter select · esc back')
    expect(panel.locator('[aria-pressed=true]')).to_have_text('Careful')
    panel.get_by_role('button', name='Enter').tap()
    expected += b'\r'
    eventually(lambda: received.read_bytes() == expected)
    output('\x1b[2J\x1b[H› ')
    expect(panel).to_be_hidden()
    expect(draft).to_be_visible()
    page.get_by_role('button', name='Show terminal', exact=True).tap()
    expect(draft).to_be_hidden()
    for key, seq in [('up',b'\x1b[A'), ('enter',b'\r'), ('esc',b'\x1b'), ('interrupt',b'\x03')]:
        page.locator('.term-host.on [data-key="'+key+'"]').tap()
        expected += seq
    eventually(lambda: received.read_bytes() == expected)
    page.locator('.tterm[data-kind=shell]').tap()
    expect(draft).to_have_value('unsent shell draft')
    for width, height in [(320, 410), (760, 355), (760, 185), (390, 740)]:
        page.set_viewport_size({'width':width, 'height':height})
        page.wait_for_timeout(120)
        for control in (draft, send, rows, page.locator('#toggle-terminal')):
            box = control.bounding_box()
            assert box and box['y'] >= 0 and box['y']+box['height'] <= height+1, (control,box)
            assert box['x'] >= 0 and box['x']+box['width'] <= width+1, (control,box)
    page.tap('#toggle-terminal')
    expect(frame.locator('h1')).to_have_text('Revised results')
    page.tap('#sidebar-files')
    page.locator('.file-row', has_text='Wide.html').tap()
    expect(frame.locator('h1')).to_have_text('Wide slide')
    page.wait_for_function('activeTab().markupZoom < 0.5')
    assert page.locator('#html-view-viewport').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    # The visual selection is inside the scaled sandbox. Its comment controls
    # should stay full size in the parent, even with a shell selected.
    frame.locator('h1').evaluate("""node => {
        document.body.focus(); getSelection().selectAllChildren(node);
    }""")
    page.locator('#comment-open').tap()
    page.locator('#comment-message').fill('Clarify the title')
    page.locator('#comment-send').tap()
    eventually(lambda: b'Clarify the title' in received.read_bytes())
    assert b'Wide slide' in received.read_bytes()
    expect(page.locator('.term-host.on')).to_have_attribute('data-kind', 'codex')
    page.tap('#toggle-terminal')
    expect(page.locator('.comment-glow').first).to_be_visible()
    # Frame-local bounding boxes omit the iframe's CSS transform.
    title = frame.locator('h1').evaluate("node => node.getBoundingClientRect().toJSON()")
    origin = page.locator('#html-preview-frame').bounding_box()
    scale = page.evaluate('activeTab().markupZoom')
    highlight = page.locator('.comment-glow').first.bounding_box()
    for axis in ('x', 'y'):
        assert abs(origin[axis] + title[axis] * scale - highlight[axis]) < 3, (title, origin, scale, highlight)
    # A server that has not yet restarted still returns an HTTP URL. Do not
    # navigate the phone there or allow it to overwrite the document.
    page.route('**/api/preview', lambda route: route.fulfill(json={
        'origin': 'http://127.0.0.1:1', 'url': 'http://127.0.0.1:1/old', 'preview_version':'1'}))
    page.tap('#sidebar-files')
    page.locator('.file-row', has_text='Local.html').tap()
    expect(frame.locator('h1')).to_have_text('Local page')
    expect(page.locator('#text-save')).to_be_disabled()
    assert not outside, outside
    assert not errors, errors
    page.close()


def main():
    with sync_playwright() as p, tempfile.TemporaryDirectory() as directory:
        agent = Path(directory)/'codex'
        agent.write_text('#!' + sys.executable + '\n' + RECEIVER)
        agent.chmod(0o755)
        for engine in ('chromium','webkit'):
            if engine == 'webkit' and not Path(p.webkit.executable_path).exists():
                continue
            browser = launch_browser(p) if engine == 'chromium' else p.webkit.launch()
            device = p.devices['Pixel 5' if engine == 'chromium' else 'iPhone 13']
            with patch.dict(os.environ, PATH=directory+os.pathsep+os.environ['PATH'], SHELL=shutil.which('bash')), \
                    isolated_server() as (url, token, root, env):
                os.environ['NB_TOKEN'] = token
                work = (root/'work').resolve()
                (work/'style.css').write_text('h1 {color:rgb(11,82,101)}')
                (work/'Wide.html').write_text('<h1 style="width:1100px">Wide slide</h1>')
                (work/'Local.html').write_text('<h1>Local page</h1>')
                (work/'plot.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"/>')
                (root/'private.json').write_text('{}')
                (work/'escape.json').symlink_to(root/'private.json')
                (work/'stats.json').write_text('{"rate":"64%"}')
                (work/'chart.js').write_text("document.getElementById('chart').textContent='Ready';"
                    "fetch('/stats.json').then(r=>r.json()).then(data=>document.getElementById('value').textContent=data.rate)")
                (work/'Report.html').write_text('<!doctype html><html><head><link rel="stylesheet" href="style.css">'
                    '</head><body><h1>Results</h1><img src="plot.svg"><div id="chart"></div>'
                    '<div id="value"></div><script src="chart.js"></script></body></html>')
                run(browser, device, url, work)
                print('PASS', engine, 'phone terminal, drafts, reconnect, one-port HTML and save', flush=True)
            browser.close()


if __name__ == '__main__':
    main()
