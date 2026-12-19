"""Run with uv run --with 'moto[s3]>=5.2,<6' --with flask-cors python tests/test_catalog_s3_ui.py."""

import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import boto3
import pyarrow as pa
import pyarrow.parquet as pq
from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def fixture():
    from moto.server import ThreadedMotoServer

    with tempfile.TemporaryDirectory() as tmp:
        credentials = Path(tmp) / 'credentials'
        credentials.write_text('[research]\naws_access_key_id = test-id\naws_secret_access_key = secret-fixture-key\n')
        server = ThreadedMotoServer(ip_address='127.0.0.1', port=0, verbose=False)
        server.start()
        try:
            endpoint = 'http://%s:%s' % server.get_host_and_port()
            os.environ.update(AWS_SHARED_CREDENTIALS_FILE=str(credentials), AWS_CONFIG_FILE=str(Path(tmp) / 'config'),
                              AWS_PROFILE='research', AWS_EC2_METADATA_DISABLED='true', AWS_DEFAULT_REGION='us-east-1',
                              GUSNOTEBOOK_TEST_S3=endpoint)
            client = boto3.Session(profile_name='research').client('s3', endpoint_url=endpoint)
            client.create_bucket(Bucket='research-lake')
            buf = io.BytesIO()
            pq.write_table(pa.table({'gene':['TP53', 'EGFR'], 'count':[5, 9]}), buf)
            for key, value in [('other/secret.csv', b'not visible'), ('project/run/study.csv', b'id,n\nA,3\n'),
                               ('project/run/genes.parquet', buf.getvalue()), ('project/run/info.json', b'{"n": 3}')]:
                client.put_object(Bucket='research-lake', Key=key, Body=value)
            rerun_isolated(__file__)
        finally:
            server.stop()


def cli(*args):
    return subprocess.check_output([sys.executable, '-m', 'gusnotebook.cli', 'data', *args], text=True)


def main():
    if os.environ.get('GUSNOTEBOOK_ISOLATED_TEST') != '1':
        fixture()
    url, endpoint = os.environ['GUSNOTEBOOK_TEST_URL'], os.environ['GUSNOTEBOOK_TEST_S3']
    local = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve() / 'work' / 'local'
    local.mkdir()
    (local / 'summary.csv').write_text('sample,value\nB,42\n')
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page(viewport={'width':1280,'height':830})
        authenticate_browser(page.context, url)
        page.set_default_timeout(8500)
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(url, wait_until='domcontentloaded')
        page.wait_for_function('booted && fileState.path')
        page.click('#sidebar-data')
        page.click('#catalog-panel-add')
        page.fill('#catalog-path', str(local))
        page.fill('#catalog-name', 'Local data')
        page.click('#catalog-apply')
        expect(page.locator('#catalog-tree')).to_contain_text('Local data')
        page.click('#catalog-add')
        page.select_option('#catalog-kind', 's3')
        expect(page.locator('#catalog-endpoint')).not_to_be_visible()
        expect(page.locator('#catalog-writable')).not_to_be_checked()
        page.select_option('#catalog-kind', 'compatible')
        page.fill('#catalog-path', 's3://research-lake/project/')
        page.fill('#catalog-name', 'Research lake')
        page.select_option('#catalog-profile', 'research')
        page.fill('#catalog-endpoint', endpoint)
        page.click('#catalog-check')
        expect(page.locator('#catalog-connection')).to_have_text('Connected')
        page.screenshot(path='/tmp/GusNotebook-s3-setup.png')
        page.click('#catalog-apply')
        expect(page.locator('#catalog-tree')).to_contain_text('Read-only')
        page.locator('#catalog-tree').get_by_text('run').click()
        expect(page.locator('#catalog-files')).to_contain_text('genes.parquet')
        page.screenshot(path='/tmp/GusNotebook-s3-files.png')
        page.locator('#catalog-files').get_by_text('genes.parquet').click()
        expect(page.locator('#catalog-info')).to_contain_text('gene')
        expect(page.locator('#catalog-info')).to_contain_text('int64')
        expect(page.locator('#catalog-copy')).to_have_attribute('title', 'Copy S3 URI')
        page.screenshot(path='/tmp/GusNotebook-s3-metadata.png')
        page.click('#catalog-transfer')
        expect(page.locator('#catalog-preview')).to_contain_text(str(local.parent / 'data/raw/genes.parquet'))
        page.select_option('#catalog-destination', label='Local data')
        expect(page.locator('#catalog-preview')).to_contain_text(str(local))
        page.fill('#catalog-filename', 'raw/genes.parquet')
        page.click('#catalog-save')
        expect(page.locator('#catalog-location')).to_have_text('Local data / raw')
        assert pq.read_table(local / 'raw' / 'genes.parquet').num_rows == 2
        root = 's3://research-lake/project/run/'
        assert root + 'study.csv' in cli('list', root)
        assert root + 'study.csv' in cli('search', 'STUDY')
        assert 'secret.csv' not in cli('search', 'secret')
        assert 'Inferred on read' in cli('info', root + 'study.csv')
        downloaded = Path(cli('download', root + 'study.csv', 'raw/study.csv').strip())
        assert downloaded == local.parent / 'data/raw/study.csv'
        assert downloaded.read_text() == 'id,n\nA,3\n'
        page.fill('#catalog-search', 'info.json')
        page.press('#catalog-search', 'Enter')
        page.locator('#catalog-files').get_by_text('info.json', exact=False).click()
        page.click('#catalog-insert')
        page.wait_for_function("cells.some(c => c.source.includes('project/run/info.json'))")
        cell = page.evaluate("cells.find(c => c.source.includes('project/run/info.json'))")
        assert 'secret-fixture-key' not in cell['source'] and 'test-id' not in cell['source']
        scope = {}
        exec(cell['source'], scope)
        assert scope['data_info'] == {'n':3}
        page.click('#nb-data')
        expect(page.locator('#inputs-source option:checked')).to_have_text('Local data')
        page.select_option('#inputs-source', label='Research lake')
        page.locator('.di-row button', has_text='run').click()
        page.get_by_label('Select genes.parquet', exact=True).check()
        page.click('#inputs-save')
        expect(page.locator('#nb-data b')).to_have_text('1')
        page.click('#nb-data')
        page.get_by_label('Remove ' + root + 'genes.parquet').click()
        page.click('#inputs-save')
        expect(page.locator('#nb-data b')).to_be_hidden()
        panel = page.locator('#catalog-panel-list')
        expect(panel).to_contain_text('S3-compatible · Read-only')
        panel.get_by_label('Expand Research lake').click()
        panel.get_by_label('Expand run').click()
        panel.get_by_text('genes.parquet', exact=True).click()
        expect(page.locator('#catalog-info')).to_contain_text('gene')
        expect(page.locator('#catalog-info')).to_contain_text(root + 'genes.parquet')
        page.click('#catalog-return')
        expect(page.locator('#catalog-location')).to_have_text('Research lake / run')
        page.get_by_label('Edit Research lake').click()
        page.check('#catalog-writable')
        page.click('#catalog-apply')
        expect(page.locator('#catalog-location')).to_have_text('Research lake')
        page.locator('#catalog-tree').get_by_text('Local data').click()
        page.locator('#catalog-files').get_by_text('summary.csv').click()
        page.click('#catalog-transfer')
        page.fill('#catalog-filename', 'results/summary.csv')
        page.click('#catalog-save')
        expect(page.locator('#catalog-location')).to_have_text('Research lake / results')
        client = boto3.Session(profile_name='research').client('s3', endpoint_url=endpoint)
        obj = client.get_object(Bucket='research-lake', Key='project/results/summary.csv')
        assert obj['Body'].read() == (local / 'summary.csv').read_bytes()
        assert 'Local data\tdefault' in cli('sources')
        page.set_viewport_size({'width':390,'height':820})
        page.locator('#catalog-tree').get_by_text('Research lake').click()
        page.locator('#catalog-tree').get_by_text('run').click()
        page.locator('#catalog-files').get_by_text('genes.parquet').click()
        expect(page.locator('#catalog-info')).to_contain_text('int64')
        expect(page.locator('#flash')).to_have_css('opacity', '0')
        page.screenshot(path='/tmp/GusNotebook-s3-phone.png')
        page.click('#catalog-insert')
        page.wait_for_function("cells.some(c => c.source.includes('project/run/genes.parquet'))")
        code = page.evaluate("cells.find(c => c.source.includes('project/run/genes.parquet')).source")
        exec(code, scope)
        assert scope['data_genes'].read(columns=['count']).to_pydict() == {'count':[5,9]}
        assert not errors, errors
        browser.close()
        print('PASS S3 profile, prefix, metadata, CLI, downloads, uploads, lazy Parquet and JSON notebook cells')


if __name__ == '__main__':
    main()
