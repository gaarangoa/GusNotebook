"""Folder history browsing and native resume, using fake CLIs and real PTYs."""

import os
import json
import shutil
import sys
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated
from test_agent_sessions import write_session


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            binary = root / 'bin'
            binary.mkdir()
            (binary / 'uv').symlink_to(shutil.which('uv'))
            for name in ('claude', 'codex'):
                path = binary / name
                path.write_text('#!/bin/sh\nprintf "Saved session test terminal\\n"\nfor arg do\n case "$arg" in --resume|resume|????????-????-????-????-????????????) printf "%s\\n" "$arg";; esac\ndone\nexec /bin/cat\n')
                path.chmod(0o755)
            # Emulate only the native metadata protocol, never model calls.
            (binary/'codex').write_text('#!'+sys.executable+'\n'+'''import json, os, sys
from pathlib import Path
if sys.argv[1:2] == ['app-server']:
    root = Path(os.environ['CODEX_HOME'])
    for line in sys.stdin:
        request = json.loads(line)
        if 'id' not in request: continue
        params = request.get('params', {})
        if request['method'] == 'thread/name/set':
            with (root/'session_index.jsonl').open('a') as stream:
                stream.write(json.dumps({'id':params['threadId'], 'thread_name':params['name']})+'\\n')
        elif request['method'] == 'thread/delete':
            for path in (root/'sessions').glob('*/*/*/*'+params['threadId']+'.jsonl'):
                path.unlink()
        print(json.dumps({'id':request['id'], 'result':{}}), flush=True)
else:
    print('Saved session test terminal', flush=True)
    print(sys.argv[-1], flush=True)
    os.execv('/bin/cat', ['/bin/cat'])
''')
            os.environ.update(CODEX_HOME=str(root/'codex'), CLAUDE_CONFIG_DIR=str(root/'claude'),
                              GUSNOTEBOOK_UV=str(binary/'uv'),
                              PATH=str(binary) + os.pathsep + os.environ['PATH'])
            rerun_isolated(__file__)
    work = (Path(os.environ['GUSNOTEBOOK_TEST_ROOT']) / 'work').resolve()
    codex, claude = Path(os.environ['CODEX_HOME']), Path(os.environ['CLAUDE_CONFIG_DIR'])
    nested = work / 'nested'
    nested.mkdir()
    leaf = nested / 'leaf'
    leaf.mkdir()
    outside = work.parent / 'unrelated'
    outside.mkdir()
    codex_id, codex_path = write_session(codex, 'codex', work, 'PCA comparison')
    claude_id, claude_path = write_session(claude, 'claude', work, 'Deck discussion <img src=x onerror=window.__injected=1>')
    write_session(codex, 'codex', nested, 'Nested analysis')
    write_session(claude, 'claude', outside, 'Unrelated session')
    results = outside / 'run' / 'batch' / 'results'
    results.mkdir(parents=True)
    write_session(codex, 'codex', outside / 'run', 'Run notes')
    write_session(claude, 'claude', results, 'Deep results')
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        context = browser.new_context(viewport={'width':1440, 'height':960})
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        previews = []
        page.on('request', lambda request: previews.append(request.url)
                if '/api/agent-sessions/preview?' in request.url else None)
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_selector('#tab-new')
        page.evaluate('path => browse(path)', str(leaf))
        button = page.get_by_role('button', name='Browse agent sessions', exact=True)
        button.click()
        dialog = page.get_by_role('dialog', name='Agent sessions', exact=True)
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role('combobox', name='Look in')).to_have_count(0)
        expect(dialog.get_by_role('combobox', name='Subfolder depth')).to_have_count(0)
        rows = dialog.locator('.agent-history-row')
        tree = dialog.get_by_role('tree', name='Folders with agent sessions')
        branch = tree.get_by_role('treeitem', name='nested', exact=True)
        work_item = tree.get_by_role('treeitem', name='work', exact=True)
        all_sessions = dialog.get_by_role('button', name='All sessions', exact=True)
        current_folder = tree.locator('[aria-current="location"]')
        expect(all_sessions).to_have_attribute('aria-pressed', 'false')
        expect(current_folder).to_have_attribute('data-path', str(leaf))
        expect(current_folder).to_have_attribute('aria-selected', 'true')
        expect(current_folder.locator(':scope > .agent-folder-line .agent-folder-count')).to_have_text('0')
        expect(rows).to_have_count(0)
        expect(dialog.locator('#agent-history-list')).to_contain_text('No saved sessions in this folder')
        expect(dialog.locator('#agent-history-folder')).to_be_hidden()
        expect(dialog.locator('.agent-history-results h3, .agent-history-folder-tag')).to_have_count(0)
        expect(dialog.locator('#agent-history-status')).to_be_empty()
        expect(tree.get_by_role('treeitem', name='/', exact=True)).to_be_visible()
        work_item.focus()
        work_item.press('ArrowLeft')
        expect(branch).to_have_count(0)
        work_item.press('ArrowRight')
        expect(branch).to_be_visible()
        work_item.press('ArrowRight')
        expect(branch).to_be_focused()
        branch.press('Enter')
        expect(branch).to_have_attribute('aria-selected', 'true')
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text('Nested analysis')
        rows.get_by_role('button', name='History', exact=True).click()
        expect(page.locator('#agent-history-folder')).to_have_text(str(nested))
        page.get_by_role('button', name='← All sessions', exact=True).click()
        expect(rows).to_have_count(1)
        work_item.press('ArrowLeft')
        expect(branch).to_have_count(0)
        page.keyboard.press('Escape')
        button.click()
        expect(current_folder).to_have_attribute('data-path', str(leaf))
        expect(current_folder).to_have_attribute('aria-selected', 'true')
        expect(current_folder.locator(':scope > .agent-folder-line')).to_be_in_viewport()
        all_sessions.click()
        expect(all_sessions).to_have_attribute('aria-pressed', 'true')
        expect(rows).to_have_count(6)
        grandparent_row = rows.filter(has_text='PCA comparison')
        expect(grandparent_row.locator('.agent-history-view')).to_have_attribute('title', f'Open this session in {work}')
        grandparent_row.get_by_role('button', name='History', exact=True).click()
        expect(page.locator('#agent-history-folder')).to_have_text(str(work))
        expect(page.locator('#agent-history-messages')).to_contain_text('PCA comparison')
        page.get_by_role('button', name='← All sessions', exact=True).click()
        expect(page.locator('#agent-history-folder')).to_be_hidden()
        grandparent_row.locator('.agent-history-view').click()
        expect(dialog).to_be_hidden()
        page.wait_for_function('terms.length === 1 && terms[0].ws.readyState === 1')
        assert page.evaluate('terms[0].cwd') == str(work)
        assert page.evaluate('terms[0].agent_session') == codex_id
        assert page.evaluate('fileState.path') == str(leaf)
        page.evaluate('closeTerminal(terms[0].id)')
        page.evaluate('path => browse(path)', str(work))
        button.click()
        expect(current_folder).to_have_attribute('data-path', str(work))
        expect(current_folder.locator(':scope > .agent-folder-line .agent-folder-count')).to_have_text('3')
        expect(current_folder).to_have_attribute('aria-selected', 'true')
        expect(rows).to_have_count(3)
        expect(page.locator('#agent-history-list')).to_contain_text('Nested analysis')
        expect(page.locator('#agent-history-list')).not_to_contain_text('Unrelated session')
        assert page.evaluate('window.__injected') is None
        expect(page.locator('.agent-history-row').get_by_role('button', name='Resume', exact=True)).to_have_count(0)
        page.locator('.agent-history-row').filter(has_text='Deck discussion').get_by_role('button', name='History', exact=True).click()
        expect(page.locator('#agent-history-messages')).to_contain_text('Here are the results.')
        expect(page.locator('#agent-history-conversation-meta')).to_contain_text(claude_id)
        assert page.evaluate('terms.length') == 0
        page.get_by_role('button', name='← All sessions', exact=True).click()
        sibling_item = tree.get_by_role('treeitem', name='unrelated', exact=True)
        sibling_count = sibling_item.locator(':scope > .agent-folder-line .agent-folder-count')
        expect(sibling_count).to_have_text('3')
        sibling_item.get_by_text('unrelated', exact=True).click()
        expect(rows).to_have_count(3)
        deep_row = rows.filter(has_text='Deep results')
        deep_row.get_by_role('button', name='History', exact=True).click()
        expect(page.locator('#agent-history-folder')).to_have_text(str(results))
        page.get_by_role('button', name='← All sessions', exact=True).click()
        expect(dialog.locator('#agent-history-status')).to_be_empty()
        expect(dialog.locator('.agent-history-results')).not_to_contain_text(str(results))
        expect(deep_row.locator('.agent-history-view')).to_have_attribute('title', f'Open this session in {results}')
        dialog.get_by_role('searchbox').fill('Deep results')
        expect(rows).to_have_count(1)
        expect(sibling_count).to_have_text('1')
        expect(rows).to_contain_text('Deep results')
        dialog.get_by_role('searchbox').fill('')
        expect(sibling_count).to_have_text('3')
        assert page.evaluate('fileState.path') == str(work)
        expect(current_folder).to_have_attribute('data-path', str(work))
        expect(sibling_item).to_have_attribute('aria-selected', 'true')
        expect(current_folder.locator(':scope > .agent-folder-line > .agent-folder-current-icon')).to_be_visible()
        expect(tree.locator('.agent-folder-current-icon')).to_have_count(1)
        all_sessions.click()
        expect(rows).to_have_count(6)
        page.screenshot(path=str(Path(tempfile.gettempdir())/'gusnb-agent-sessions.png'))
        current_folder.get_by_text('work', exact=True).click()
        expect(rows).to_have_count(3)
        page.locator('#agent-history-provider').select_option('codex')
        expect(page.locator('.agent-history-row')).to_have_count(2)
        page.locator('#agent-history-query').fill('PCA')
        expect(page.locator('.agent-history-row')).to_have_count(1)
        for theme in ('dark', 'light'):
            page.evaluate('theme => AppAppearance.update({theme})', theme)
            expect(dialog).to_be_visible()
        preview_count = len(previews)
        page.route('**/api/terminals*', lambda route: route.fulfill(status=400, json={'error':'Resume test failure'}))
        page.locator('.agent-history-view').click()
        expect(page.locator('#agent-history-error')).to_contain_text('Resume test failure')
        expect(dialog).to_be_visible()
        expect(page.locator('#agent-history-catalog')).to_be_visible()
        expect(page.locator('#agent-history-detail')).to_be_hidden()
        page.unroute('**/api/terminals*')
        page.locator('.agent-history-view').click()
        expect(dialog).to_be_hidden()
        page.wait_for_function('terms.length === 1 && terms[0].ws.readyState === 1')
        expect(page.locator('.term-host.on')).to_contain_text('Saved session test terminal')
        expect(page.locator('.term-host.on')).to_contain_text(codex_id)
        assert page.evaluate('terms[0].kind') == 'codex'
        assert page.evaluate('terms[0].project') is None
        assert len(previews) == preview_count
        first = page.evaluate('terms[0].id')
        button.click()
        expect(page.locator('.agent-history-row')).to_have_count(1)
        page.locator('.agent-history-view').click()
        expect(dialog).to_be_hidden()
        assert page.evaluate('terms.length') == 1
        assert page.evaluate('activeTerm') == first
        # The native session reference survives browser reattachment.
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function('terms.length === 1 && terms[0].ws.readyState === 1')
        assert page.evaluate('terms[0].agent_session') == codex_id
        button.click()
        expect(current_folder).to_have_attribute('aria-selected', 'true')
        expect(rows).to_have_count(3)
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(button).to_be_focused()
        page.evaluate('path => browse(path)', str(outside))
        button.click()
        expect(rows).to_have_count(3)
        expect(current_folder).to_have_attribute('data-path', str(outside))
        expect(current_folder).to_have_attribute('aria-selected', 'true')
        expect(page.locator('#agent-history-list')).to_contain_text('Unrelated session')
        expect(page.locator('#agent-history-list')).to_contain_text('Deep results')
        page.keyboard.press('Escape')
        page.evaluate('path => browse(path)', str(work))
        button.click()
        expect(rows).to_have_count(3)
        claude_row = page.locator('.agent-history-row').filter(has_text='Deck discussion')
        claude_row.get_by_role('button', name='Rename session', exact=True).click()
        expect(page.locator('#ask-back')).to_be_visible()
        page.locator('#ask-input').fill('Claude analysis notes')
        page.locator('#ask-ok').click()
        expect(page.locator('#agent-history-list')).to_contain_text('Claude analysis notes')
        assert json.loads(claude_path.read_text().splitlines()[-1])['customTitle'] == 'Claude analysis notes'

        codex_row = page.locator('.agent-history-row').filter(has_text='PCA comparison')
        codex_row.get_by_role('button', name='History', exact=True).click()
        assert page.evaluate('terms.length') == 1
        page.get_by_role('button', name='Rename', exact=True).click()
        page.locator('#ask-input').fill('PCA result notes')
        page.locator('#ask-ok').click()
        expect(page.locator('#agent-history-conversation-title')).to_have_text('PCA result notes')
        expect(page.locator('#term-tabs .tn')).to_have_text('PCA result notes')
        expect(page.locator('#agent-history-delete')).to_be_disabled()
        page.get_by_role('button', name='← All sessions', exact=True).click()
        expect(page.locator('#agent-history-list')).to_contain_text('PCA result notes')

        claude_row = page.locator('.agent-history-row').filter(has_text='Claude analysis notes')
        claude_row.get_by_role('button', name='Delete session', exact=True).click()
        page.locator('#ask-back').get_by_role('button', name='Cancel', exact=True).click()
        assert claude_path.exists()
        claude_row.get_by_role('button', name='Delete session', exact=True).click()
        page.locator('#ask-ok').click()
        expect(rows).to_have_count(2)
        assert not claude_path.exists()
        assert codex_path.exists()

        # A rename survives reattachment and resumes the same native ID.
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function('terms.length === 1 && terms[0].ws.readyState === 1')
        assert page.evaluate('terms[0].label') == 'PCA result notes'
        button.click()
        rows.filter(has_text='PCA result notes').locator('.agent-history-view').focus()
        page.keyboard.press('Enter')
        expect(dialog).to_be_hidden()
        assert page.evaluate('terms.length') == 1
        assert page.evaluate('terms[0].agent_session') == codex_id
        # A second workspace can cancel from the list or confirm from History.
        original = page.evaluate('activeTerm')
        owner = page.evaluate('sessionList.find(s => s.id === currentSession).name')
        target = page.evaluate("""root => api('/api/sessions', {method:'POST',
            body: JSON.stringify({name:'Analysis', root, switch:false})})""", str(work))
        other = context.new_page()
        other.set_viewport_size({'width': 390, 'height': 844})
        other.on('pageerror', lambda error: errors.append(str(error)))
        other.goto(url + '?session=' + target['id'], wait_until='domcontentloaded')
        other.wait_for_function('booted')
        other.locator('#toggle-terminal').click()
        expect(other.locator('#agent-pane .terminal-draft')).to_have_count(0)
        other.click('#agent-history-button')
        other.select_option('#agent-history-provider', 'codex')
        expect(other.locator('#agent-history-provider')).to_have_value('codex')
        assert other.evaluate('terms.length') == 0
        other_row = other.locator('.agent-history-row').filter(has_text='PCA result notes')
        other_row.locator('.agent-history-view').click()
        expect(other.locator('#ask-title')).to_contain_text('Analysis')
        expect(other.locator('#ask-hint')).to_contain_text('“' + owner + '”')
        expect(other.locator('#ask-hint')).to_contain_text('PCA result notes')
        other.locator('#ask-back').get_by_role('button', name='Cancel', exact=True).click()
        expect(other.locator('#agent-history-back')).to_be_visible()
        assert other.evaluate('terms.length') == 0
        assert page.evaluate('activeTerm') == original
        assert page.evaluate('terms[0].ws.readyState') == 1
        other_row.get_by_role('button', name='History', exact=True).click()
        other.locator('#agent-history-resume').click()
        other.get_by_role('button', name='Close and resume here', exact=True).click()
        expect(other.locator('#agent-history-back')).to_be_hidden()
        other.wait_for_function('terms.length === 1 && terms[0].ws.readyState === 1')
        assert other.evaluate('terms[0].agent_session') == codex_id
        assert other.evaluate('activeTerm') != original
        page.wait_for_function('terms.length === 0 && activeTerm === null')
        expect(page.locator('#window-switcher')).to_be_hidden()
        assert codex_path.exists()
        other.evaluate('closeTerminal(activeTerm)')
        other.close()
        button.click()
        codex_row = page.locator('.agent-history-row').filter(has_text='PCA result notes')
        expect(codex_row.get_by_role('button', name='Delete session', exact=True)).to_be_enabled()
        codex_row.get_by_role('button', name='Delete session', exact=True).click()
        page.locator('#ask-ok').click()
        expect(rows).to_have_count(1)
        assert not codex_path.exists()
        assert (work/'notebook.ipynb').exists()
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function('booted')
        button.click()
        expect(work_item).to_have_attribute('aria-selected', 'true')
        expect(rows).to_have_count(1)
        branch.get_by_text('nested', exact=True).click()
        expect(rows).to_have_count(1)
        rows.get_by_role('button', name='Delete session', exact=True).click()
        page.locator('#ask-ok').click()
        expect(branch).to_have_count(0)
        expect(work_item).to_have_attribute('aria-selected', 'true')
        expect(dialog.locator('#agent-history-list')).to_contain_text('No saved sessions in this folder')
        all_sessions.click()
        expect(rows).to_have_count(3)

        # The current directory remains accessible even without any saved sessions.
        page.route('**/api/agent-sessions?*', lambda route: route.fulfill(json={
            'folders': {}, 'sessions': [], 'providers': [], 'total': 0, 'next_offset': None,
        }))
        dialog.get_by_role('button', name='Refresh', exact=True).click()
        expect(page.locator('#agent-history-list')).to_have_text('No saved agent sessions on this machine.')
        expect(current_folder).to_have_attribute('data-path', str(work))
        assert not errors, errors
        browser.close()
        print('PASS: folder catalog, previews, native rename/delete, cross-workspace resume, cancellation, and persistence')


if __name__ == '__main__':
    main()
