"""One input at a time, live chat, interactive setup and terminal switching."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from test_terminal_clipboard_ui import RECEIVER, eventually
from ui_server import authenticate_browser, launch_browser, rerun_isolated


# Claude enables paste while its initial folder trust menu is still active.
# Invoke the real launch hook after the test user chooses, or immediately on
# subsequent launches. This process only records bytes, never runs a model.
CLAUDE = r'''
import json, os, shlex, subprocess, sys, tty
from pathlib import Path
tty.setraw(0)
path = Path.cwd() / 'claude-input'
first = not path.exists()
with path.open('ab', buffering=0) as received:
    os.write(1, b'\x1b[?2004h')
    if first:
        os.write(1, b'Quick safety check:\r\n> No, exit\r\n  Yes, I trust this folder\r\n')
        while True:
            data = os.read(0, 8192)
            if not data: sys.exit()
            received.write(data)
            if b'\r' in data: break
        if path.read_bytes() != b'\x1b[B\r': sys.exit(1)
    os.write(1, b'\x1b[2J\x1b[HReady\r\n')
    settings = Path(sys.argv[sys.argv.index('--settings') + 1])
    command = json.loads(settings.read_text())['hooks']['SessionStart'][0]['hooks'][0]['command']
    subprocess.run(shlex.split(command), input=b'{}', check=True, timeout=5)
    while True:
        data = os.read(0, 8192)
        if not data: break
        received.write(data)
'''


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temp:
            for name in ('codex', 'claude', 'test-shell'):
                command = Path(temp) / name
                command.write_text('#!' + sys.executable + '\n' + (CLAUDE if name == 'claude' else RECEIVER))
                command.chmod(0o755)
            # Sessions put uv's bin directory first. Keep that directory local
            # too, so an installed CLI cannot shadow a recording test double.
            (Path(temp) / 'uv').symlink_to(shutil.which('uv') or '/usr/bin/false')
            os.environ.update(PATH=temp + os.pathsep + os.environ['PATH'], GUSNOTEBOOK_UV=str(Path(temp) / 'uv'),
                              CODEX_HOME=temp, CLAUDE_CONFIG_DIR=temp, SHELL=str(Path(temp) / 'test-shell'))
            rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    work = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']) / 'work'
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        context = browser.new_context(viewport={'width': 1440, 'height': 890})
        page = context.new_page()
        page.set_default_timeout(7000)
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        # An old browser choice cannot bring back a terminal during startup.
        page.add_init_script("""
          localStorage.setItem('gusnotebook.appearance', JSON.stringify({agentInput:'terminal'}));
          window.exposedTerminal = false;
          function checkFrame() {
            const screen = document.querySelector('.term-host.on:not([data-kind=shell]) .term-screen');
            if (screen && getComputedStyle(screen).visibility === 'visible') window.exposedTerminal = true;
            requestAnimationFrame(checkFrame);
          }
          requestAnimationFrame(checkFrame);
        """)
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        picker = page.locator('#window-switcher')
        launch = page.get_by_role('button', name='New chat', exact=True)
        expect(picker).to_be_hidden()
        expect(launch).to_be_visible()
        expect(page.locator('#agent-pane > .bar')).to_have_count(0)
        expect(page.locator('#agent-pane .chat-header #agent-history-button')).to_be_visible()
        expect(page.locator('#sidebar-rail #agent-history-button')).to_have_count(0)
        expect(page.locator('#sidebar-rail button[onclick*="shell"]')).to_have_count(0)
        expect(page.locator('#agent-pane .chat-header #new-terminal')).to_be_visible()
        def choose(kind, action='new'):
            launch.click()
            page.click(f'#agent-menu [data-action={action}][data-kind={kind}]')

        def switch(kind):
            picker.click()
            page.click(f'#window-menu [data-kind={kind}]')

        draft = page.locator('.term-host.on .terminal-draft')
        submit = page.locator('.term-host.on [type=submit]')
        rows = page.locator('.term-host.on .xterm-rows')
        log = page.locator('.term-host.on .chat-messages')
        replies = log.locator('.chat-reply')
        status = page.locator('.term-host.on .chat-status')

        def hook(**data):
            session, terminal = page.evaluate('[currentSession,activeTerm]')
            response = page.context.request.post(url + 'api/prompt', data=data, headers={
                'X-Session-Id': session, 'X-Terminal-Id': terminal})
            assert response.ok, response.text()

        def output(text):
            page.evaluate("text => new Promise(done => findTerm(activeTerm).term.write(text, done))", text)

        bubble = page.locator('.term-host.on .terminal-compose')
        expect(page.locator('#agent-views, #agent-chat, #chat-splitter')).to_have_count(0)
        expect(page.locator('#agent-pane .terminal-draft')).to_have_count(0)
        launch.press('ArrowDown')
        expect(page.locator('#agent-menu [data-action=new]')).to_have_text(['Codex', 'Pi', 'Claude'])
        page.keyboard.press('Escape')
        expect(launch).to_be_focused()
        assert not page.evaluate('terms.length')
        choose('claude')
        expect(draft).to_have_attribute('placeholder', 'Message Claude…')
        page.wait_for_function('skillList.length')
        menu = page.locator('.agent-commands:visible')
        panel = page.locator('.term-host.on .agent-command-panel')
        chosen = panel.locator('.command-choice[aria-pressed=true]')
        draft.fill('/d3')
        expect(menu).to_have_attribute('aria-label', 'Claude commands')
        menu.get_by_text('/notebook-skills:d3-visualization', exact=True).click()
        expect(draft).to_have_value('/notebook-skills:d3-visualization ')
        expect(draft).to_be_focused()
        expect(menu).to_have_count(0)
        assert page.evaluate('terms.length') == 1
        draft.fill('Check this folder')
        draft.press('Enter')
        expect(rows).to_contain_text('No, exit')
        expect(draft).to_have_value('Check this folder')
        expect(submit).to_be_disabled()
        expect(page.locator('.term-host.on .terminal-keys')).to_be_hidden()
        claude = work / 'claude-input'
        expect(draft).to_be_visible()
        review = page.get_by_role('button', name='Review setup')
        expect(review).to_be_visible()
        expect(rows).to_be_hidden()
        assert not page.evaluate('exposedTerminal')
        assert claude.read_bytes() == b''
        # Only real terminal input is allowed to handle interactive menus.
        review.click()
        expect(draft).to_be_hidden()
        page.locator('.term-host.on .term-screen').click()
        page.keyboard.press('ArrowDown')
        page.keyboard.press('Enter')
        expect(rows).to_contain_text('Ready')
        expect(submit).to_be_enabled()
        assert claude.read_bytes() == b'\x1b[B\r'
        draft.press('Enter')
        eventually(lambda: claude.read_bytes() == b'\x1b[B\r\x1b[200~Check this folder\x1b[201~\r')
        expect(draft).to_have_value('')
        expect(draft).to_be_focused()
        hook(prompt='Check this folder', turn_id='first')
        expect(status).to_have_text('Working…')
        output('\r\n❯ Check this folder\r\n⏺ Bash(echo DO_NOT_SHOW)')
        expect(status).to_have_text('Running a command')
        expect(log).not_to_contain_text('DO_NOT_SHOW')
        output('\r\n❯ Check this folder\r\n⏺ Looking at')
        expect(replies).to_contain_text('Looking at')
        expect(status).to_have_text('Writing reply…')
        output(' the folder')
        expect(replies).to_contain_text('Looking at the folder')
        hook(finished=True, turn_id='first', answer='The folder contains **three files**.')
        expect(replies.locator('strong')).to_have_text('three files')
        expect(status).to_be_hidden()
        expect(log.locator('article')).to_have_count(2)
        assert 'Quick safety' not in log.inner_text()
        assert page.evaluate('terms.length') == 1
        draft.fill('/d3')
        draft.press('Tab')
        expect(draft).to_have_value('/notebook-skills:d3-visualization ')
        draft.press_sequentially('draw a map')
        draft.press('Enter')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[200~/notebook-skills:d3-visualization draw a map\x1b[201~\r'))
        expect(rows).to_be_hidden()
        expect(draft).to_be_visible()
        expect(panel).to_be_hidden()
        expect(log.locator('article')).to_have_count(2)
        page.click('#close-window')
        expect(picker).to_be_hidden()
        expect(draft).to_have_count(0)
        # A command can be the first submission to an already approved agent.
        choose('claude')
        page.wait_for_function('activeAgentTerm()?.agent_ready')
        draft.fill('/help')
        draft.press('Enter')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[200~/help\x1b[201~\r'))
        expect(rows).to_be_hidden()
        # Claude briefly draws completions before replacing them with help.
        output('\r\n  ❯ /help  Show commands\r\n──────────\r\n❯ /help')
        page.wait_for_timeout(100)
        expect(panel).to_be_hidden()
        output('\x1b[2J\x1b[H▔▔▔▔▔▔▔▔\r\nHelp  General  Commands\r\n←/→ to switch · esc to close')
        expect(panel).to_contain_text('General')
        draft.press('ArrowRight')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[C'))
        draft.press('Escape')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[C\x1b'))
        output('\x1b[2J\x1b[H──────────\r\n❯ ')
        expect(panel).to_be_hidden()
        expect(log.locator('article')).to_have_count(0)
        page.evaluate('closeTerminal(activeTerm)')
        before = claude.read_bytes()
        choose('claude')
        draft.fill('Start in an approved folder')
        expect(draft).to_have_value('Start in an approved folder')
        expect(submit).to_be_enabled()
        assert claude.read_bytes() == before
        draft.press('Enter')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[200~Start in an approved folder\x1b[201~\r'))
        expect(draft).to_have_value('')
        draft.fill('Draft for Claude')

        launch.click()
        expect(draft).to_have_value('Draft for Claude')
        assert page.evaluate('terms.length') == 1
        page.click('#agent-menu [data-action=new][data-kind=codex]')
        expect(rows).to_contain_text('CLIPBOARDWORD')
        expect(picker).to_have_attribute('data-kind', 'codex')
        assert page.evaluate('terms.length') == 2
        first_codex = page.evaluate('activeTerm')
        draft.fill('First Codex draft')
        choose('codex')
        page.wait_for_function('terms.length === 3 && activeAgentTerm()?.kind === "codex"')
        assert page.evaluate('activeTerm') != first_codex
        expect(draft).to_have_value('')
        picker.click()
        names = page.locator('#window-menu [data-kind=codex] strong').all_text_contents()
        assert names == [names[0], names[0] + ' (2)']
        expect(picker).to_have_text(names[1])
        page.keyboard.press('Escape')
        expect(picker).to_be_focused()
        page.click('#close-window')
        assert page.evaluate('activeTerm') == first_codex
        expect(picker).to_have_text(names[0])
        expect(draft).to_have_value('First Codex draft')
        draft.fill('')
        expect(draft).to_have_css('font-size', '12px')
        expect(draft).to_have_attribute('placeholder', 'Message Codex…')
        height = bubble.bounding_box()['height']
        assert picker.bounding_box()['y'] < bubble.bounding_box()['y']
        assert picker.bounding_box()['x'] + picker.bounding_box()['width'] <= launch.bounding_box()['x']
        assert height <= 40
        assert bubble.bounding_box()['y'] + height >= 870
        expect(rows).to_be_hidden()
        area = page.locator('.term-host.on .agent-conversation').bounding_box()
        assert area['height'] > 730 and area['y'] + area['height'] <= bubble.bounding_box()['y']
        draft.fill('Summarize the data.')
        draft.press('Shift+Enter')
        draft.press_sequentially('Include a table.')
        question = draft.input_value()
        assert '\n' in question and bubble.bounding_box()['height'] > height
        submit.click()
        logfile = work / 'codex-input'
        eventually(lambda: logfile.exists() and logfile.read_bytes().endswith(b'\r'))
        assert logfile.read_bytes() == b'\x1b[200~' + question.encode() + b'\x1b[201~\r'
        expect(draft).to_have_value('')
        assert bubble.bounding_box()['height'] == height
        expect(log.locator('.chat-user')).to_have_text(question)
        hook(prompt=question, turn_id='one')
        expect(status).to_have_text('Working…')
        output('\r\n› Summarize the data.\r\n  Include a table.\r\n• Revenue grew')
        expect(replies).to_contain_text('Revenue grew')
        page.evaluate("window.liveReply = document.querySelector('.term-host.on .chat-reply')")
        output(' by 12%')
        expect(replies).to_contain_text('Revenue grew by 12%')
        answer = ('**Revenue grew by 12%.**\n\n| Quarter | Revenue |\n|---|---|\n| Q1 | 100 |\n| Q2 | 112 |\n\n'
                  '~~~python\nprint(112 / 100 - 1)\n~~~\n\n<script>window.chatScriptRan=true</script>\n\n' +
                  'More detail.\n\n' * 45)
        hook(finished=True, turn_id='one', answer=answer)
        expect(replies.locator('strong')).to_have_text('Revenue grew by 12%.')
        expect(replies.locator('table tr')).to_have_count(3)
        expect(replies.locator('pre code')).to_have_text('print(112 / 100 - 1)')
        assert page.evaluate("liveReply === document.querySelector('.term-host.on .chat-reply')")
        assert not page.evaluate('window.chatScriptRan')
        assert 'CLIPBOARDWORD' not in log.inner_text()
        scroll = page.locator('.term-host.on .chat-scroll')
        scroll.evaluate('el => el.scrollTop = 0')
        latest = page.get_by_role('button', name='Jump to latest message')
        expect(latest).to_be_visible()
        hook(prompt='Next question', turn_id='two')
        expect(status).to_have_text('Working…')
        choose('claude', 'continue')
        draft.fill('Continue from here')
        draft.press('Enter')
        expect(page.get_by_text('Could not send. Wait for Codex', exact=False)).to_be_visible()
        expect(draft).to_have_value('Continue from here')
        assert page.evaluate('terms.length') == 2
        hook(finished=True, turn_id='two', answer='Next answer')
        expect(replies.last).to_contain_text('Next answer')
        assert scroll.evaluate('el => el.scrollTop') == 0
        latest.click()
        expect(latest).to_be_hidden()
        expect(replies.last).to_be_in_viewport()
        # Send continues in the source folder even after browsing elsewhere.
        elsewhere = work / 'elsewhere'
        elsewhere.mkdir()
        page.evaluate('path => browse(path)', str(elsewhere))
        before = claude.read_bytes()
        expect(page.locator('.term-host.on .handoff-note')).to_contain_text('shares recent messages with Claude')
        draft.press('Enter')
        eventually(lambda: len(claude.read_bytes()) > len(before) and claude.read_bytes().endswith(b'\x1b[201~\r'))
        sent = claude.read_bytes()[len(before):]
        assert sent.startswith(b'\x1b[200~Continue from here')
        assert b'Revenue grew by 12%' in sent and b'Next answer' in sent
        assert b'CLIPBOARDWORD' not in sent and b'Draft for Claude' not in sent
        assert Path(page.evaluate('activeAgentTerm().cwd')).resolve() == work.resolve()
        expect(replies.last).to_have_attribute('aria-label', 'Codex')
        expect(log.locator('.chat-user').last).to_have_text('Continue from here')
        # Claude wraps larger bracketed pastes in both the hook and native log.
        # Matching that wrapped prompt must remove the optimistic message.
        wrapped = '\n\n<pasted_content id="ab12">\n' + sent[6:-7].decode() + '\n</pasted_content id="ab12">\n'
        hook(prompt=wrapped, turn_id='continued')
        expect(status).to_have_text('Working…')
        hook(finished=True, turn_id='continued', answer='Continued on Claude')
        expect(status).to_be_empty()
        expect(log.locator('.chat-user')).to_have_count(3)
        expect(replies.last).to_have_attribute('aria-label', 'Claude')
        expect(replies.last).to_contain_text('Continued on Claude')
        expect(log).not_to_contain_text('GusNotebook handoff')
        expect(log).not_to_contain_text('pasted_content')
        next_context = page.evaluate("AgentChat.handoff(activeAgentTerm(), 'pi')")
        assert next_context.count('GusNotebook handoff') == 1
        assert '["codex","Next answer"]' in next_context and '["claude","Continued on Claude"]' in next_context
        assert page.evaluate('text => cellPromptCaption(text)', wrapped) == 'Continue from here'
        # Reattach in a fresh view without discarding the other tabs' test drafts.
        restored = context.new_page()
        restored.goto(page.url, wait_until='domcontentloaded')
        restored_log = restored.locator('.term-host.on .chat-messages')
        expect(restored_log.locator('.chat-user')).to_have_count(3)
        expect(restored_log.locator('.chat-reply')).to_have_count(3)
        expect(restored_log.locator('.chat-reply').last).to_contain_text('Continued on Claude')
        expect(restored.locator('.term-host.on .chat-status')).to_be_empty()
        restored.close()
        draft.fill('Follow up')
        draft.press('Enter')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[200~Follow up\x1b[201~\r'))
        page.evaluate('path => browse(path)', str(work))
        expect(draft).to_have_attribute('placeholder', 'Message Claude…')
        expect(picker).to_have_attribute('data-kind', 'claude')
        page.evaluate('closeTerminal(activeTerm)')
        expect(picker).to_have_attribute('data-kind', 'codex')
        expect(replies.last).to_contain_text('Next answer')
        draft.fill('/')
        expect(menu).to_have_attribute('aria-label', 'Codex commands')
        expect(menu).to_contain_text('/worktree')
        expect(menu).not_to_contain_text('/session')
        expect(menu).not_to_contain_text('/notebook-skills:')
        draft.press('ArrowDown')
        draft.press('Tab')
        expect(draft).to_have_value('/compact ')
        draft.fill('/mo')
        draft.press('Escape')
        expect(menu).to_have_count(0)
        expect(draft).to_be_visible()
        expect(draft).to_have_value('/mo')
        draft.fill('/rev')
        draft.press('Shift+Enter')
        expect(draft).to_have_value('/rev\n')
        expect(menu).to_have_count(0)
        draft.fill('/mod')
        before = logfile.read_bytes()
        draft.press('Enter')
        eventually(lambda: logfile.read_bytes() == before + b'\x1b[200~/model\x1b[201~\r')
        expect(rows).to_be_hidden()
        expect(draft).to_be_visible()
        menu_frame = ('\x1b[2J\x1b[HSelect Model and Effort\r\n'
                      '› 1. Small     Fast\r\n  2. Large     Detailed\r\n  enter select · esc back')
        output(menu_frame)
        expect(chosen).to_contain_text('Small')
        panel.get_by_text('Large', exact=False).click()
        eventually(lambda: logfile.read_bytes().endswith(b'\x1b[B'))
        output(menu_frame.replace('› 1.', '  1.').replace('  2.', '› 2.'))
        expect(chosen).to_contain_text('Large')
        draft.press('Enter')
        eventually(lambda: logfile.read_bytes().endswith(b'\x1b[B\r'))
        output('\x1b[2J\x1b[HSelect Reasoning Level\r\n› 1. Low\r\n  2. High\r\nenter select · esc back')
        expect(chosen).to_have_text('Low')
        draft.press('ArrowDown')
        draft.press('Escape')
        eventually(lambda: logfile.read_bytes().endswith(b'\x1b[B\r\x1b[B\x1b'))
        output(menu_frame)
        expect(chosen).to_contain_text('Small')
        panel.get_by_role('button', name='Close command').click()
        eventually(lambda: logfile.read_bytes().endswith(b'\x1b[B\x1b\x1b'))
        output('\x1b[2J\x1b[HReady\r\n\r\nCLIPBOARDWORD\r\n\r\n› ')
        expect(panel).to_be_hidden()
        expect(rows).to_be_hidden()
        expect(draft).to_have_value('')
        expect(log.locator('.chat-user')).to_have_count(2)
        # A Codex lock can appear before any command, or instead of a picker.
        # The old transcript must never become choices or consume the draft.
        blocked = page.locator('.term-host.on .codex-lock')
        lock_screen = ('\x1b[2J\x1b[H• Ran a previous tool\r\n'
                       '  🔒   This conversation is open in another app\r\n'
                       '  r to retry\r\nClose it there and press R to continue here.\r\n'
                       '   r retry   f fork   ←/esc command center   ⌃c/q\r\n  exit   ⌃t transcript')
        draft.fill('Keep this unsent')
        output(lock_screen)
        expect(blocked).to_be_visible()
        expect(blocked).not_to_contain_text('previous tool')
        expect(draft).to_be_disabled()
        expect(submit).to_be_disabled()
        before = logfile.read_bytes()
        blocked.get_by_role('button', name='Retry').click()
        eventually(lambda: logfile.read_bytes() == before + b'r')
        output(lock_screen)
        blocked.get_by_role('button', name='Fork').click()
        eventually(lambda: logfile.read_bytes() == before + b'rf')
        output('\x1b[2J\x1b[HReady\r\nCLIPBOARDWORD\r\n› ')
        expect(blocked).to_be_hidden()
        expect(draft).to_be_enabled()
        expect(draft).to_have_value('Keep this unsent')
        draft.fill('/model')
        draft.press('Enter')
        expect(draft).to_have_value('')
        output(lock_screen)
        expect(blocked).to_be_visible()
        expect(panel).to_be_hidden()
        blocked.get_by_role('button', name='Command center').click()
        eventually(lambda: logfile.read_bytes().endswith(b'\r\x1b'))
        output('\x1b[2J\x1b[HAgent command center\r\n  › Test chat\r\nesc back · enter open')
        expect(panel).to_contain_text('Test chat')
        expect(panel).not_to_contain_text('previous tool')
        output('\x1b[2J\x1b[HReady\r\nCLIPBOARDWORD\r\n› ')
        expect(panel).to_be_hidden()
        draft.fill('/custom-cmd argument')
        expect(menu).to_have_count(0)
        submit.click()
        eventually(lambda: logfile.read_bytes().endswith(b'\x1b[200~/custom-cmd argument\x1b[201~\r'))
        expect(rows).to_be_hidden()
        expect(draft).to_be_focused()
        for text in ('/tmp/file.txt', '/model\nsecond line', 'use /model', '/foo \x1b[201~'):
            assert not page.evaluate('s => AgentCommands.isCommand(s)', text)
        draft.fill('What is the trend in the measurements collected in the last few months?')
        narrow = bubble.bounding_box()['height']
        assert narrow > height
        page.evaluate("changePanelWidth('terminal', 620)")
        page.wait_for_function("h => document.querySelector('.term-host.on .terminal-compose').offsetHeight < h",
                               arg=narrow)
        page.evaluate("changePanelWidth('terminal', 360)")
        page.wait_for_function("h => document.querySelector('.term-host.on .terminal-compose').offsetHeight >= h",
                               arg=int(narrow))
        draft.fill('Keep this draft')
        draft.press('Escape')
        expect(draft).to_be_visible()
        page.get_by_role('button', name='Show terminal', exact=True).click()
        expect(draft).to_be_hidden()
        expect(rows).to_be_visible()
        page.keyboard.type('native')
        eventually(lambda: logfile.read_bytes().endswith(b'native'))
        expect(draft).to_have_value('Keep this draft')
        page.get_by_role('button', name='Return to chat').click()
        expect(draft).to_be_visible()
        expect(rows).to_be_hidden()
        switch('claude')
        expect(picker).to_have_attribute('data-kind', 'claude')
        expect(draft).to_have_value('Draft for Claude')
        switch('codex')
        expect(picker).to_have_attribute('data-kind', 'codex')
        expect(draft).to_have_value('Keep this draft')
        expect(page.locator('#set-agent-input')).to_have_count(0)
        page.get_by_role('button', name='Show terminal', exact=True).click()
        expect(rows).to_be_visible()
        page.reload()
        page.wait_for_function('terms.length === 2')
        switch('codex')
        expect(draft).to_be_visible()
        expect(rows).to_be_hidden()
        expect(rows).to_contain_text('CLIPBOARDWORD')
        assert not page.evaluate('exposedTerminal')
        expect(replies.last).to_contain_text('Next answer')
        page.get_by_role('button', name='New terminal in the directory shown in Files').click()
        expect(page.locator('.term-host.on')).to_have_attribute('data-kind', 'shell')
        expect(draft).to_be_hidden()
        switch('claude')
        draft.fill('/d3')
        expect(menu).to_contain_text('/notebook-skills:d3-visualization')
        draft.fill('After reconnect')
        draft.press('Enter')
        eventually(lambda: claude.read_bytes().endswith(b'\x1b[200~After reconnect\x1b[201~\r'))
        switch('codex')
        page.set_viewport_size({'width':390, 'height':760})
        page.click('#toggle-terminal')
        expect(launch).to_be_in_viewport()
        expect(picker).to_be_in_viewport()
        expect(rows).to_be_hidden()
        expect(page.locator('.term-host.on .terminal-keys')).to_be_hidden()
        expect(page.locator('#agent-pane textarea.terminal-draft:visible')).to_have_count(1)
        draft.fill('/rev')
        draft.evaluate("""el => el.dispatchEvent(new InputEvent('beforeinput',
            {bubbles:true, cancelable:true, inputType:'insertLineBreak'}))""")
        expect(draft).to_have_value('/review ')
        draft.fill('Phone question')
        draft.evaluate("""el => el.dispatchEvent(new InputEvent('beforeinput',
            {bubbles:true, cancelable:true, inputType:'insertLineBreak'}))""")
        eventually(lambda: logfile.read_bytes().endswith(b'Phone question\x1b[201~\r'))
        assert logfile.read_bytes().count(b'Phone question') == 1

        # The same scoped transcript updates the small progress row, never the chat log.
        sid = str(uuid4())
        native = Path(os.environ['CODEX_HOME']) / 'sessions' / '2026' / '12' / '16' / f'rollout-{sid}.jsonl'
        native.parent.mkdir(parents=True, exist_ok=True)
        native.write_text(json.dumps(dict(type='session_meta', payload=dict(id=sid, cwd=str(work), source='cli'))) + '\n')

        def tool(name, **args):
            call = dict(type='function_call', name=name, arguments=json.dumps(args))
            with native.open('a') as stream:
                stream.write(json.dumps(dict(timestamp=time.time(), type='response_item', payload=call)) + '\n')

        progress = page.locator('.term-host.on .chat-progress')
        elapsed = progress.locator('.chat-elapsed')
        recent = progress.get_by_role('button', name='Recent actions')
        hook(prompt='Phone question', session_id=sid, turn_id='mobile')
        tool('read_file', path='/private/src/analysis.py')
        expect(status).to_have_text('Reading analysis.py')
        expect(recent).to_be_hidden()
        tool('exec_command', cmd='pytest -q DO_NOT_SHOW')
        tool('apply_patch', input='DO_NOT_SHOW')
        expect(status).to_have_text('Editing files')
        expect(elapsed).not_to_have_text('0:00')
        expect(elapsed).not_to_be_empty()
        recent.click()
        expect(progress.locator('li')).to_have_text(['Reading analysis.py', 'Running tests', 'Editing files'])
        expect(progress).not_to_contain_text('DO_NOT_SHOW')
        expect(log).not_to_contain_text('analysis.py')
        hook(finished=True, turn_id='mobile', answer='Done')
        expect(progress).to_be_hidden()
        expect(progress.locator('li')).to_have_count(0)
        handoff = page.evaluate("AgentChat.handoff(activeAgentTerm(), 'claude')")
        assert 'Done' in handoff and 'analysis.py' not in handoff and 'Running tests' not in handoff
        hook(prompt='Next question', session_id=sid, turn_id='next')
        expect(status).to_have_text('Working…')
        tool('exec_command', cmd='git status')
        expect(status).to_have_text('Checking Git')
        expect(recent).to_be_hidden()
        page.get_by_role('button', name='Interrupt agent').click()
        expect(status).to_have_text('Interrupt requested.')
        expect(elapsed).to_be_empty()
        hook(finished=True, turn_id='next')
        expect(progress).to_be_hidden()

        # The adjacent shell must not take priority over another live agent.
        assert page.evaluate('terms.map(t => t.kind)') == ['claude', 'codex', 'shell']
        page.click('#close-window')
        expect(picker).to_have_attribute('data-kind', 'claude')
        page.click('#close-window')
        expect(picker).to_have_attribute('data-kind', 'shell')
        page.click('#close-window')
        expect(picker).to_be_hidden()
        expect(page.locator('#agent-pane .terminal-draft')).to_have_count(0)
        expect(launch).to_be_visible()
        assert not errors, errors
        browser.close()
    print('PASS: Compact message box, native terminal, interactive setup, drafts and settings')


if __name__ == '__main__':
    main()
