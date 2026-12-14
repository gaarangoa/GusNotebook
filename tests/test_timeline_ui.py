"""Exercise the read-only timeline against real saved records in a disposable workspace."""

import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from playwright.sync_api import expect, sync_playwright

from ui_server import authenticate_browser, isolated_server, launch_browser


def main():
    with tempfile.TemporaryDirectory() as native, patch.dict(os.environ, CODEX_HOME=native, CLAUDE_CONFIG_DIR=native), \
            isolated_server() as (url, token, root, env), sync_playwright() as playwright:
        browser = launch_browser(playwright)
        os.environ['NB_TOKEN'] = token
        page = browser.new_page(viewport={'width':1440, 'height':960})
        page.set_default_timeout(6500)
        errors, unexpected = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('request', lambda req: unexpected.append(req.url) if 'example.invalid' in req.url else None)
        authenticate_browser(page.context, url)
        api = page.context.request
        def post(endpoint, body):
            res = api.post(url + 'api/' + endpoint, data=body)
            assert res.ok, res.text()
            return res.json()
        work = (root/'work').resolve()
        deck = work/'review.html'
        title_slide = ''.join('<section class="slide"><h1>' + name + '</h1></section>'
                              for name in ('Study overview','Methods','Cohorts'))
        deck.write_text(title_slide + '<section class="slide"><h1>Response by cohort</h1></section>')
        post('open', {'path':str(deck)})
        notebook = api.get(url+'api/notebook').json()
        cell = notebook['cells'][0]['id']
        post('focus', {'cell_id':cell})
        for prompt, source in [('Set up the cohort totals','totals = [50, 60]'),
                               ('Use percentages on slide 4 and keep the sample sizes.',
                                'rates = 100 * responders / totals\nplot(rates, unit="%")')]:
            post('prompt',{'prompt':prompt})
            assert api.patch(url+'api/cells/'+cell, data={'source':source,'undoable':True}).ok
            if source.startswith('totals'):
                run = api.post(url+'api/cells/'+cell+'/run', data={}, headers={'X-Terminal-Id':'cli'})
                assert run.ok, run.text()
        # Keep the regular live HTML renderer out of this static history check.
        post('close', {'path':str(deck)})
        deck.write_text(title_slide + '''<style>body{background:#f3f8fa;color:#23465a;padding:14px}
        h1{font-family:Georgia;font-weight:400}p{color:white;background:#18756c;padding:7px}</style>
        <section class="slide"><h1>Response rates by cohort</h1><p style="width:64%">Cohort A · 64%</p>
        <p style="width:70%">Cohort B · 70%</p><small>Cohort A · n = 50 &nbsp; Cohort B · n = 60</small>
        </section>
        <script>parent.__injected=true</script><img src="https://example.invalid/track" onerror="parent.__injected=true">
        <meta http-equiv="refresh" content="0;url=https://example.invalid/go">''')
        # Leave the recording open. The timeline must never finish it implicitly.
        active = next(g for g in api.get(url+'api/history').json()['groups'] if g['active'])
        post('cells/'+cell+'/history',{'kind':'note','note':'Check the denominators.'})
        before = (root/'state'/'history'/(active['id']+'.json')).read_bytes()
        page.goto(url,wait_until='domcontentloaded')
        page.wait_for_function('booted')
        history = page.locator('#sidebar-timeline')
        history.click()
        dialog = page.get_by_role('dialog', name='History', exact=True)
        events = page.locator('#timeline-events')
        preview = page.frame_locator('#timeline-preview iframe')
        expect(dialog).to_be_visible()
        expect(page.locator('#timeline-scope')).to_have_value(str(work))
        row = events.locator('.tl-event').filter(has_text='Changes to review.html')
        row.click()
        expect(preview.locator('h1')).to_have_text('Response rates by cohort')
        expect(page.locator('#timeline-slide')).to_have_value('3')
        page.select_option('#timeline-slide', '0')
        expect(preview.locator('h1')).to_have_text('Study overview')
        page.select_option('#timeline-slide', '3')
        expect(events.get_by_text('Changes to notebook.ipynb')).to_have_count(0)
        dialog.get_by_role('button',name='Before',exact=True).click()
        expect(preview.locator('h1')).to_have_text('Response by cohort')
        dialog.get_by_role('button',name='After',exact=True).click()
        expect(preview.locator('h1')).to_have_text('Response rates by cohort')
        images = Path(tempfile.gettempdir())/'gusnb-timeline'
        images.mkdir(exist_ok=True)
        dialog.screenshot(path=str(images/'timeline.png'))
        dialog.get_by_role('button',name='By request',exact=True).click()
        expect(events.locator('.tl-group')).to_have_count(2)
        expect(events.locator('.tl-group').filter(has_text='Use percentages').locator('.tl-event')).to_have_count(2)
        expect(events.locator('.tl-group').filter(has_text='Note added')).to_have_count(0)
        events.get_by_text('Set up the cohort totals', exact=True).click()
        expect(page.locator('#timeline-detail')).to_contain_text('No saved reply is linked')
        events.get_by_text('Cell executed', exact=True).click()
        expect(page.locator('#timeline-preview')).to_contain_text('totals = [50, 60]')
        events.locator('.tl-group').filter(has_text='Use percentages').get_by_text('Cell edited').click()
        expect(page.locator('#timeline-preview')).to_contain_text('+rates =')
        expect(page.locator('.tl-linked')).to_have_count(2)
        dialog.get_by_role('button',name='Document',exact=True).click()
        expect(page.locator('#timeline-cell')).to_be_visible()
        expect(page.locator('#timeline-scope')).to_have_value(str(work/'notebook.ipynb'))
        expect(row).to_have_count(0)
        page.locator('#timeline-cell').select_option(cell)
        dialog.locator('.tl-full').click()
        expect(dialog.locator('[data-mode=session]')).to_have_attribute('aria-pressed','true')
        expect(row).to_be_visible()
        expect(page.locator('#timeline-detail h2')).to_have_text('Cell edited')
        page.evaluate("AppAppearance.update({theme:'dark'})")
        for w,h in [(1300,880),(820,800),(390,780),(320,640)]:
            page.set_viewport_size({'width':w,'height':h})
            assert dialog.evaluate('node=>node.scrollWidth<=node.clientWidth'),w
            assert events.evaluate('node=>node.scrollWidth<=node.clientWidth'),w
        dialog.screenshot(path=str(images/'mobile.png'))
        page.keyboard.press('Escape')
        expect(dialog).to_be_hidden()
        expect(history).to_be_focused()
        assert page.evaluate('window.__injected') is None
        assert not errors and not unexpected,(errors,unexpected)
        assert (root/'state'/'history'/(active['id']+'.json')).read_bytes()==before
        browser.close()
        print('PASS: history scopes, request groups, static preview, diff, focus and mobile layout',images)


if __name__=='__main__':
    main()
