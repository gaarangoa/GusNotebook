"""Choose catalog and ad hoc data for two documents in one session."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def main():
    rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    root = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve()
    research = root / 'Research'
    (research / 'Cohorts').mkdir(parents=True)
    (research / 'Cohorts' / 'study.csv').write_text('score\n4\n')
    (research / 'samples.csv').write_text('id,value\nA,3\n')
    extra = root / 'Local'
    extra.mkdir()
    (extra / 'notes.tsv').write_text('sample\tnote\n')
    html = root / 'report.html'
    html.write_text('<h1>Research report</h1>')
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page(viewport={'width': 1360, 'height': 800})
        authenticate_browser(page.context, url)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.set_default_timeout(6000)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        notebook = page.evaluate('active')
        page.evaluate("""path => api('/api/data/sources', {method:'POST',
          body:JSON.stringify({action:'add', path, name:'Research data', writable:true})})""", str(research))
        page.click('#nb-data')
        expect(page.locator('#inputs-source option:checked')).to_have_text('Research data')
        page.get_by_label('Select samples.csv', exact=True).check()
        page.get_by_label('Select Cohorts', exact=True).check()
        page.locator('.di-row button', has_text='Cohorts').click()
        study = page.get_by_label('Select study.csv', exact=True)
        expect(study).to_be_checked()
        expect(study).to_be_disabled()
        page.select_option('#inputs-source', '')
        page.fill('#inputs-path', str(extra))
        page.press('#inputs-path', 'Enter')
        page.get_by_label('Select notes.tsv', exact=True).check()
        page.click('#inputs-save')
        expect(page.locator('#nb-data b')).to_have_text('3')
        page.reload(wait_until='domcontentloaded')
        expect(page.locator('#nb-data b')).to_have_text('3')
        page.click('#nb-data')
        expect(page.get_by_label('Select samples.csv', exact=True)).to_be_checked()
        page.screenshot(path='/tmp/GusNotebook-document-data.png')
        page.set_viewport_size({'width': 390, 'height': 810})
        page.wait_for_function("document.getElementById('inputs-save').getBoundingClientRect().bottom <= innerHeight")
        page.evaluate("() => Promise.all(document.getAnimations().filter(a => a.effect?.getTiming().iterations === 1).map(a => a.finished.catch(() => {})))")
        page.screenshot(path='/tmp/GusNotebook-document-data-mobile.png')
        assert page.locator('#inputs-dialog').evaluate('el => el.scrollWidth <= el.clientWidth')
        page.get_by_label('Remove ' + str(extra / 'notes.tsv')).click()
        page.click('#inputs-save')
        expect(page.locator('#nb-data b')).to_have_text('2')
        page.click('#nb-data')
        expect(page.locator('#inputs-count')).to_have_text('Only selected data · 2')
        page.keyboard.press('Escape')
        expect(page.locator('#inputs-dialog')).to_be_hidden()
        page.set_viewport_size({'width': 1360, 'height': 800})
        page.evaluate('p => openFile(p)', str(html))
        expect(page.locator('#html-data')).to_be_visible()
        page.click('#html-data')
        expect(page.locator('#inputs-count')).to_have_text('No data restrictions')
        page.check('#inputs-current')
        page.click('#inputs-save')
        expect(page.locator('#html-data b')).to_have_text('1')
        page.screenshot(path='/tmp/GusNotebook-document-data-html.png')
        page.set_viewport_size({'width': 390, 'height': 810})
        page.click('#html-data')
        expect(page.locator('#inputs-current')).to_be_checked()
        page.click('#inputs-clear')
        page.click('#inputs-save')
        expect(page.locator('#html-data b')).to_be_hidden()
        page.evaluate('p => switchTab(p)', notebook)
        expect(page.locator('#nb-data b')).to_have_text('2')
        assert len(page.evaluate("async () => (await api('/api/data/sources')).sources")) == 1
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    main()
