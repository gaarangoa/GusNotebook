"""Browse two temporary sources through the real app and CLI."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq
from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def cli(*args):
    return subprocess.check_output([sys.executable, '-m', 'gusnotebook.cli', 'data', *args], text=True)


def main():
    rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    root = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve()
    folder, archive = root / 'data', root / 'archive'
    raw = folder / 'raw'
    raw.mkdir(parents=True)
    (folder / 'processed').mkdir()
    (raw / 'studies').mkdir()
    archive.mkdir()
    (raw / 'samples.csv').write_text('id,count\nA,1\n')
    (raw / 'study.json').write_text('{}')
    (archive / 'tcga.csv').write_text('study,count\n')
    pq.write_table(pa.table(dict(sample=['A', 'B'], score=[0.1, 0.2])), raw / 'mutations.parquet')
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page(viewport={'width': 1360, 'height': 800})
        authenticate_browser(page.context, url)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.set_default_timeout(6000)
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        page.click('#sidebar-data')
        expect(page.locator('#catalog-status')).to_contain_text('Add a local folder')
        for path, name in ((folder, 'Research data'), (archive, 'Shared archive')):
            page.click('#catalog-add')
            page.fill('#catalog-path', str(path))
            page.fill('#catalog-name', name)
            if path == folder:
                page.click('#catalog-browse')
                expect(page.locator('#dirpick-ok')).to_be_enabled()
                page.click('#dirpick-ok')
                expect(page.locator('#catalog-path')).to_have_value(str(path))
            assert page.is_checked('#catalog-writable') == (path == folder)
            page.click('#catalog-apply')
            expect(page.locator('#catalog-tree')).to_contain_text(name)
        expect(page.locator('#catalog-tree')).to_contain_text('Read-only')
        assert 'Research data\tdefault' in cli('sources')
        assert 'tcga.csv' in cli('search', 'TCGA')
        assert 'processed' in cli('list')
        assert 'samples.csv' in cli('register', 'raw/samples.csv', '--note', 'First delivery')
        assert json.loads(cli('info', 'raw/samples.csv'))['note'] == 'First delivery'
        page.fill('#catalog-search', 'tcga')
        expect(page.locator('#catalog-files')).to_contain_text('tcga.csv')
        page.locator('#catalog-tree').get_by_text('Research data').click()
        page.locator('#catalog-tree').get_by_text('raw').click()
        expect(page.locator('#catalog-files')).to_contain_text('samples.csv')
        (raw / 'counts.tsv').write_text('sample\tcount\n')
        page.click('#catalog-refresh')
        expect(page.locator('#catalog-files')).to_contain_text('counts.tsv')
        page.screenshot(path='/tmp/GusNotebook-data-catalog.png')
        page.locator('#catalog-files').get_by_text('mutations.parquet').click()
        expect(page.locator('#catalog-info')).to_contain_text('score')
        page.screenshot(path='/tmp/GusNotebook-data-file.png')
        page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
        page.click('#catalog-copy')
        expect(page.locator('#flash')).to_have_text('Path copied')
        assert page.evaluate('navigator.clipboard.readText()') == str(raw / 'mutations.parquet')
        page.keyboard.press('Escape')
        page.set_viewport_size({'width':390, 'height':820})
        assert page.locator('#catalog-dialog').evaluate('d => d.scrollWidth <= d.clientWidth')
        page.locator('#catalog-files').get_by_text('samples.csv').click()
        expect(page.locator('#catalog-info')).to_contain_text('First delivery')
        page.click('#catalog-insert')
        page.wait_for_function("cells.some(c => c.source.includes('pd.read_csv(data_samples)'))")
        page.click('#sidebar-data')
        expect(page.locator('#catalog-files')).to_contain_text('processed')
        page.locator('#catalog-tree').get_by_text('raw').click()
        expect(page.locator('#catalog-files')).to_contain_text('samples.csv')
        expect(page.locator('#flash')).to_have_css('opacity', '0')
        page.screenshot(path='/tmp/GusNotebook-data-mobile.png')
        page.set_viewport_size({'width':1360, 'height':800})
        page.get_by_label('Edit Shared archive').click()
        page.check('#catalog-writable')
        page.check('#catalog-default')
        page.click('#catalog-apply')
        expect(page.locator('#catalog-location')).to_have_text('Shared archive')
        assert 'Shared archive\tdefault' in cli('sources')
        page.get_by_label('Edit Shared archive').click()
        page.click('#catalog-remove')
        page.click('#ask-ok')
        expect(page.locator('#catalog-tree')).not_to_contain_text('Shared archive')
        assert (archive / 'tcga.csv').is_file() and 'Research data\tdefault' in cli('sources')
        page.keyboard.press('Escape')
        expect(page.locator('#catalog-back')).not_to_be_visible()
        assert not errors, errors
        browser.close()
        print('Data catalog desktop, mobile, CLI and notebook insertion passed.')


if __name__ == '__main__':
    main()
