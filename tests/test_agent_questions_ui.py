"""Unsolicited CLI questions in Chat, using recording PTYs and xterm frames."""
import os
from pathlib import Path
import shutil
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright
from test_terminal_clipboard_ui import RECEIVER, eventually
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        with tempfile.TemporaryDirectory() as temp:
            for kind in ('claude', 'codex', 'pi'):
                command = Path(temp) / kind
                command.write_text('#!' + sys.executable + '\n' + RECEIVER)
                command.chmod(0o755)
            (Path(temp) / 'uv').symlink_to(shutil.which('uv') or '/usr/bin/false')
            os.environ.update(PATH=temp + os.pathsep + os.environ['PATH'], GUSNOTEBOOK_UV=str(Path(temp) / 'uv'),
                              CODEX_HOME=temp, CLAUDE_CONFIG_DIR=temp)
            rerun_isolated(__file__)

    url = os.environ['GUSNOTEBOOK_TEST_URL']
    root = Path(os.environ['GUSNOTEBOOK_TEST_ROOT'])
    (root / 'state' / 'settings.json').write_text('{"pi_model":"test"}')
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={'width':1440, 'height':880}, has_touch=True)
        page.set_default_timeout(5000)
        errors = []
        page.on('pageerror', lambda err: errors.append(str(err)))
        authenticate_browser(page.context, url)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        host = page.locator('.term-host.on')
        panel = host.locator('.agent-command-panel')
        selected = panel.locator('.command-choice[aria-pressed=true]')
        draft = host.locator('.terminal-draft')
        submit = host.locator('[type=submit]')
        rows = host.locator('.xterm-rows')
        enter = panel.get_by_role('button', name='Enter', exact=True)

        def launch(kind):
            page.click('#new-chat')
            page.click(f'#agent-menu [data-action=new][data-kind={kind}]')
            expect(host).to_have_attribute('data-kind', kind)
            expect(rows).to_contain_text('CLIPBOARDWORD')
            return root / 'work' / (kind + '-input')

        def output(frame, kind=None):
            page.evaluate('''([frame, kind]) => new Promise(done => {
                const t = kind ? terms.find(t => t.kind === kind) : activeAgentTerm();
                t.term.write(frame, done);
            })''', ['\x1b[2J\x1b[H' + frame.replace('\n', '\r\n'), kind])

        # Startup choices don't depend on SessionStart or a slash command.
        claude = launch('claude')
        draft.fill('My unsent draft')
        trust = ('────────────\n Trust this folder?\n │ /tmp/example\n\n'
                 ' ❯ No, exit\n   Yes, I trust this folder\n\n enter to confirm · esc to cancel')
        output(trust)
        expect(selected).to_have_text('No, exit')
        expect(panel).to_contain_text('/tmp/example')
        expect(rows).to_be_hidden()
        expect(submit).to_be_disabled()
        draft.press('Enter')
        selected.click()
        panel.get_by_text('Yes, I trust this folder').click()
        eventually(lambda: claude.read_bytes() == b'\x1b[B')
        output(trust.replace('❯ No', '  No').replace('   Yes', ' ❯ Yes'))
        expect(selected).to_have_text('Yes, I trust this folder')
        enter.click()
        eventually(lambda: claude.read_bytes() == b'\x1b[B\r')
        output('────────────\n❯ ')
        expect(panel).to_be_hidden()
        expect(draft).to_have_value('My unsent draft')
        expect(submit).to_be_disabled()  # Still waiting for the real launch hook.

        # Claude can omit the Enter hint on permissions. Show what is being
        # approved and require a separate confirmation even for the default.
        output('Previous output\n────────────\n Bash command\n Show the example\n'
               '╌╌╌╌╌╌╌╌\n echo example\n╌╌╌╌╌╌╌╌\n Do you want to proceed?\n'
               ' ❯ 1. Yes\n   2. No\n\n tab to amend · esc to cancel')
        expect(selected).to_have_text('Yes')
        expect(panel).to_contain_text('echo example')
        expect(panel).not_to_contain_text('Previous output')
        selected.click()
        output('Working…')
        expect(panel).to_be_hidden()
        assert claude.read_bytes() == b'\x1b[B\r'

        codex = launch('codex')
        draft.fill('Choose the columns')
        draft.press('Enter')
        expect(draft).to_have_value('')
        before = codex.read_bytes()
        approval = ('• Running DO_NOT_SHOW\n\n  Would you like to run the following command?\n'
                    '  Reason: Inspect columns\n  $ echo example\n\n› 1. Yes, proceed (y)\n'
                    "  2. No, and tell Codex what to do differently\n\n  Press enter to confirm or esc to cancel")
        # A past question followed by the ordinary composer is no longer active.
        output(approval + '\n\n› Ask Codex to do anything\n  ? for shortcuts')
        page.wait_for_timeout(130)
        expect(panel).to_be_hidden()
        output(approval)
        expect(selected).to_have_text('Yes, proceed (y)')
        expect(panel).to_contain_text('$ echo example')
        expect(panel).not_to_contain_text('DO_NOT_SHOW')
        expect(host.locator('.chat-progress')).to_be_hidden()
        expect(host.locator('.chat-stop')).to_be_hidden()
        draft.press('ArrowDown')
        eventually(lambda: codex.read_bytes() == before + b'\x1b[B')
        draft.press('Escape')
        eventually(lambda: codex.read_bytes() == before + b'\x1b[B\x1b')
        output('Working…')
        expect(panel).to_be_hidden()
        draft.fill('Keep this for later')
        question = ('› Choose the columns\n\n  Question 1/2 (2 unanswered)\n  Which example?\n\n'
                    '  › 1. First    Use the first example\n    2. Second   Another example\n\n')
        output(question + '  tab to add notes | enter to submit answer\n  ←/→ to navigate questions | esc to interrupt')
        expect(selected).to_contain_text('First')
        expect(panel).not_to_contain_text('Choose the columns')
        expect(submit).to_be_disabled()
        expect(rows).to_be_hidden()
        page.get_by_role('button', name='Show terminal', exact=True).click()
        expect(rows).to_be_visible()
        output('Working…')
        page.get_by_role('button', name='Return to chat').click()
        expect(panel).to_be_hidden()
        output(question + '  tab to add notes | enter to submit answer\n  ←/→ to navigate questions | esc to interrupt')
        panel.get_by_role('button', name='Tab').click()
        output(question + '  › Add notes\n\n  tab or esc to clear notes\n  enter to submit answer')
        expect(draft).to_have_attribute('placeholder', 'Type your answer…')
        draft.press_sequentially('ok')
        draft.press('Enter')
        eventually(lambda: codex.read_bytes() == before + b'\x1b[B\x1b\tok\r')
        output('› ')
        expect(panel).to_be_hidden()
        expect(draft).to_have_value('Keep this for later')
        expect(submit).to_be_enabled()
        expect(host.locator('.chat-messages')).not_to_contain_text('Which example?')

        # A background agent can ask for multiple answers while another tab is open.
        options = ('Previous tool output\n────────────\n  Ask  Columns   Submit\n\n'
                   '  Which columns do you want?\n  ❯ 1. [ ] First\n           Sample ID\n'
                   '    2. [ ] Second\n    3. [ ] Type something else\n       Next\n\n'
                   '  ←/→ to switch · space to toggle · esc to cancel')
        output(options, 'claude')
        expect(panel).to_be_hidden()
        page.click('#window-switcher')
        page.click('#window-menu [data-kind=claude]')
        expect(panel).to_contain_text('Which columns do you want?')
        expect(panel).not_to_contain_text('Previous tool output')
        expect(panel.locator('.command-choice')).to_have_count(4)
        panel.get_by_role('button', name='Space').click()
        eventually(lambda: claude.read_bytes().endswith(b'\r '))
        output(options.replace('[ ] First', '[✔] First').replace('❯ 1.', '  1.').replace('       Next', '  ❯    Next')
               .replace('space to toggle', 'enter to confirm'))
        expect(selected).to_have_text('Next')
        expect(panel.get_by_role('button', name='Space')).to_be_hidden()
        expect(draft).to_have_value('My unsent draft')

        pi = launch('pi')
        page.set_viewport_size({'width':390, 'height':760})
        page.click('#toggle-terminal')
        frame = ('Private transcript\n──────────────────\n\n  Use this example?\n\n → Yes\n   No\n\n'
                 ' ↑↓ navigate  enter select\n escape/ctrl+c cancel\n\n──────────────────\n'
                 '/private/path\n0.0%/1.0M (auto)\x1b[2A')
        output(frame)
        expect(selected).to_have_text('Yes')
        expect(panel).not_to_contain_text('Private transcript')
        expect(panel).not_to_contain_text('/private/path')
        expect(enter).to_be_in_viewport()
        panel.get_by_role('button', name='No', exact=True).tap()
        eventually(lambda: pi.read_bytes() == b'\x1b[B')
        output(frame.replace('→ Yes', '  Yes').replace('   No', ' → No'))
        expect(selected).to_have_text('No')
        enter.tap()
        eventually(lambda: pi.read_bytes() == b'\x1b[B\r')
        output('──────────────────\n\n──────────────────\n/private/path')
        expect(panel).to_be_hidden()
        expect(rows).to_be_hidden()
        assert not errors, errors
        browser.close()
    print('PASS: live Claude, Codex and Pi questions, draft isolation and touch controls')


if __name__ == '__main__':
    main()
