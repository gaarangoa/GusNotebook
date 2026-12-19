"""Configure output destinations across sessions on desktop and mobile."""
import os
from pathlib import Path
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def main():
    rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    base = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve()
    root = base / 'Experiment'
    artifacts = base / 'Outputs'
    root.mkdir()
    artifacts.mkdir()
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page(viewport={'width':1280,'height':820})
        authenticate_browser(page.context, url)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.set_default_timeout(6500)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        previous = page.evaluate('currentSession')
        page.click('#tab-new')
        page.get_by_role('menuitem', name='Session', exact=True).click()
        page.fill('#sinstr-name', 'Experiment')
        page.fill('#sinstr-root', str(root))
        expect(page.locator('#sinstr-organization')).to_have_value('standard')
        expect(page.locator('#sinstr-folders')).to_be_hidden()
        page.locator('#sinstr-form').screenshot(path='/tmp/GusNotebook-session-setup.png')
        page.click('#sinstr-save')
        page.wait_for_function('path => fileState.path === path && sessionList.some(s => s.id === currentSession && s.name === "Experiment")', arg=str(root))
        assert list(root.iterdir()) == [root / '.gitignore']
        sid = page.evaluate('currentSession')
        page.click('#sidebar-data')
        page.click('#catalog-artifacts')
        expect(page.locator('#sinstr-basics')).to_be_hidden()
        page.click('#sinstr-artifacts-pick')
        page.fill('#dirpick-manual', str(artifacts))
        page.click('#dirpick-ok')
        expect(page.locator('#sinstr-artifacts')).to_have_value(str(artifacts))
        expect(page.locator('#sinstr-writes')).to_have_value('off')
        page.locator('#sinstr-form').screenshot(path='/tmp/GusNotebook-artifacts.png')
        page.click('#sinstr-save')
        expect(page.locator('#catalog-artifacts-path')).to_have_attribute('title', str(artifacts))
        page.screenshot(path='/tmp/GusNotebook-session-catalog.png')
        with page.expect_response(lambda r: r.url.endswith('/api/sessions/' + sid) and
                                  'browser_path' in (r.request.post_data or '')) as saved:
            page.evaluate('path => browse(path)', str(base))
        assert saved.value.json()['browser_path'] == str(base)
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function('p => booted && fileState.path === p', arg=str(base))
        page.click('#sidebar-git')
        expect(page.locator('#git-root')).to_have_text(str(root))
        if not page.locator('#sessions').is_visible():
            page.click('#sidebar-sessions')
        page.click('.session-row.current .note')
        expect(page.locator('#sinstr-artifacts')).to_have_value(str(artifacts))
        expect(page.locator('#sinstr-root')).to_have_value(str(root))
        page.select_option('#sinstr-organization', 'custom')
        page.fill('#sinstr-folders [data-folder=results]', 'publish')
        page.select_option('#sinstr-writes', 'on')
        expect(page.locator('#sinstr-reuse')).to_be_visible()
        page.set_viewport_size({'width':390, 'height':780})
        expect(page.locator('#sinstr-save')).to_be_in_viewport()
        page.locator('#sinstr-save').focus()
        page.wait_for_function('document.body.classList.contains("phone-layout") || document.querySelector(".phone-layout")')
        page.screenshot(path='/tmp/GusNotebook-session-mobile.png', animations='disabled')
        assert page.locator('#sinstr-form').evaluate('el => el.scrollWidth <= el.clientWidth')
        page.click('#sinstr-save')
        expect(page.locator('#sinstr-back')).to_be_hidden()
        result = page.evaluate("api('/api/data/output')")
        assert result['paths']['figures'] == str(artifacts / 'publish/figures')
        assert result['paths']['scripts'] == str(root / 'code/src')
        assert result['allow_dataset_writes']
        page.evaluate('sid => switchSession(sid)', previous)
        assert not page.evaluate("api('/api/data/output')")['artifacts']
        # The submitting terminal's session must win even if a browser just switched.
        env = dict(os.environ, NB_SESSION=sid, NB_TERMINAL='')
        command = [sys.executable, '-m', 'gusnotebook.cli']
        output = subprocess.check_output(command + ['data', 'output', 'figures', 'plot.svg'],
                                         text=True, env=env).strip()
        assert Path(output) == artifacts / 'publish/figures/plot.svg'
        assert Path(output).parent.is_dir()
        context = subprocess.check_output(command + ['prompt-context'], input='{"prompt":"Make a plot"}',
                                          text=True, env=env)
        assert str(artifacts) in context and 'publish/' in context
        page.evaluate('sid => switchSession(sid)', sid)
        assert page.evaluate("api('/api/data/output')")['artifacts'] == str(artifacts)
        assert not errors, errors
        browser.close()
    print('PASS: Session layout, folder picker, catalog, mobile, navigation and persistence')


if __name__ == '__main__':
    main()
