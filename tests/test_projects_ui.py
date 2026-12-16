"""Normal terminal → HTML editor → linked Jupyter notebook, on a disposable server.

Uses the real terminal CLI, uv notebook kernel, D3 output and Git without model calls.
"""

import json
import os
import re
from pathlib import Path
import shlex
import subprocess
import sys
import time

from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated
from gusnotebook.skills import BUNDLED_DIR, code_of
from gusnotebook.terminals import FOCUS_CONTEXT, FOCUS_HOOK


def main():
    rerun_isolated(__file__)
    url = os.environ["GUSNOTEBOOK_TEST_URL"]
    work = Path(os.environ["GUSNOTEBOOK_TEST_ROOT"]).resolve() / "work"
    source = work / "measurements.csv"
    source.write_text("x,y,z\n1,8,3\n2,4,9\n3,7,5\n4,3,1\n5,2,8\n6,6,4\n")
    cli = str(Path(sys.executable).parent / "gusnb")
    with sync_playwright() as playwright:
        browser = launch_browser(playwright)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, has_touch=True)
        authenticate_browser(page.context, url)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("booted")
        expect(page.locator('#project-workspace')).to_have_count(0)
        page.evaluate("openTerminal(null, 'shell').then(t => t.id)")
        page.wait_for_function("activeTerm && findTerm(activeTerm)?.ws?.readyState === WebSocket.OPEN")
        terminal_id = page.evaluate('activeTerm')
        env = {**os.environ, "NB_TERMINAL": terminal_id, "NB_SESSION": page.evaluate('currentSession')}
        # Create through the real, already-open PTY, as the terminal agent does.
        command = shlex.join([cli, 'project', 'create', 'Browser Study-01', str(work)])
        page.evaluate("cmd => findTerm(activeTerm).ws.send(cmd + '\\r')", command + ' > ' + shlex.quote(str(work / 'created.json')))
        page.wait_for_function("active?.endsWith('/Browser Study-01/results/reports/deck.html')", timeout=15000)
        expect(page.locator('#html-preview-frame')).to_be_visible()
        def check_toolbar(selector):
            expect(page.locator('#project-links, #document-tools-toggle, #document-tools-panel')).to_have_count(0)
            expect(page.locator('#project-setup')).to_be_hidden()
            header = page.locator('.app-header').bounding_box()
            bar = page.locator(selector).bounding_box()
            assert bar['y'] == header['y'] + header['height']

        def open_project_file(path):
            if not page.locator('#file-list').is_visible():
                page.locator('#sidebar-files').click()
            page.evaluate('folder => browse(folder)', str(path.parent))
            page.locator(f'#file-list .file-row[data-path="{path}"]').click()

        report_tab = page.locator('#tabs .tab[data-path$="/Browser Study-01/results/reports/deck.html"]')
        check_toolbar('#textpane .thead')
        language = page.locator('#text-lang')
        expect(language).to_be_hidden()
        for selector in ('#html-view-controls', '#text-save', '#text-reload'):
            expect(page.locator('#textpane .thead ' + selector)).to_be_visible()
        document = page.locator('.left').bounding_box()
        assert page.locator('#agent-pane').bounding_box()['x'] >= document['x'] + document['width']
        assert page.evaluate('activeTerm') == terminal_id
        expect(page.locator('#project-create-back')).not_to_be_visible()

        def command(*args, payload=None):
            result = subprocess.run([cli, 'project', *args], env=env, cwd=work,
                                    input=json.dumps(payload) if payload is not None else None,
                                    capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, result.stderr
            return json.loads(result.stdout)

        def finish(kind):
            deadline = time.monotonic() + 180
            while True:
                status = command('status')['job']
                if status['kind'] == kind and status['status'] != 'running':
                    break
                assert time.monotonic() < deadline, status
                page.wait_for_timeout(250)
            assert status['status'] == 'completed', status
            return command('context')

        project = command('context')
        pid = project['id']
        assert command('inputs')['status'] == 'empty'
        # The user edits the policy; source registration is not an access grant.
        policy = Path(project['path'])/'data/access.yaml'
        open_project_file(policy)
        expect(page.locator('#text-editor')).to_be_visible()
        check_toolbar('#textpane .thead')
        expect(language).to_be_visible()
        expect(page.locator('#text-save')).to_have_accessible_name('Save')
        expect(page.locator('#text-editor')).to_have_value(re.compile('version: 1'))
        page.locator('#text-editor').fill('version: 1\nfiles:\n  - ' + json.dumps(str(source)) + '\ndirectories: []\n')
        page.evaluate('saveText()')
        assert str(source) in policy.read_text()
        assert command('inputs')['files'] == [str(source)]
        assert command('inputs', str(source))['entries'][0]['size'] == source.stat().st_size
        report_tab.click()
        registered = command('source', str(source))
        assert registered['sources'][0]['path'] == str(source)
        assert registered['sources'][0]['storage'] == 'reference'
        assert not (Path(project['path'])/'data/inputs').exists()
        assert len(command('source', str(source))['sources']) == 1
        expect(page.locator('#project-agent')).to_have_count(0)
        frame = page.frame_locator('#html-preview-frame')
        expect(frame.locator('.slide')).to_have_count(5)
        expect(frame.get_by_role('heading', name='Browser Study-01', exact=True)).to_be_visible()
        assert page.evaluate('findTerm(activeTerm).project') == pid
        assert 'analysis.ipynb' in page.locator('#tabs').inner_text()
        command('prepare')
        project = finish('prepare')
        root = Path(project['path'])
        notebook_path = root / 'code/notebooks/analysis.ipynb'
        code = code_of((BUNDLED_DIR / 'd3-visualization/SKILL.md').read_text()).replace(
            'data = [{"label": "A", "value": 18}, {"label": "B", "value": 32}, {"label": "C", "value": 24}]',
            'import random\nrng = random.Random(7)\n# Explicitly requested synthetic example.\n'
            'data = [{"label": label, "value": rng.randint(10, 40)} for label in ["A", "B", "C"]]')
        nb_cli = [cli, '-n', str(notebook_path)]
        added = subprocess.run(nb_cli + ['add', '-'], env=env, input=code, cwd=work,
                               capture_output=True, text=True, timeout=60)
        assert added.returncode == 0, added.stderr
        cell_id = re.search(r'added code cell (\S+)', added.stdout).group(1)
        processed = root/'data/processed/cohort.csv'
        preparation = ('import pandas as pd\n'
                       f'raw = pd.read_csv({str(source)!r})\n'
                       'cohort = raw.loc[raw["x"] >= 3].copy()\n'
                       f'cohort.to_csv({str(processed)!r}, index=False)\n')
        made_data = subprocess.run(nb_cli + ['add', '-'], env=env, input=preparation, cwd=work,
                                   capture_output=True, text=True, timeout=60)
        assert made_data.returncode == 0, made_data.stderr
        data_cell = re.search(r'added code cell (\S+)', made_data.stdout).group(1)
        recorded = command('data', '--file', '-', payload={
            'path':'data/processed/cohort.csv', 'inputs':['measurements'],
            'description':'Measurements with x at least three', 'transformation':'Exclude x below three',
            'parameters':{'minimum_x':3}, 'producer':{'path':str(notebook_path), 'cell_id':data_cell}})
        assert recorded['processed_data'][0]['producer']['execution_observed']
        assert len(command('data')['processed_data']) == 1
        open_project_file(root/'data/README.md')
        expect(page.locator('#markdown-preview')).to_be_visible()
        check_toolbar('#textpane .thead')
        expect(language).to_be_hidden()
        page.locator('#markdown-source-button').click()
        expect(page.locator('#text-editor')).to_be_visible()
        expect(language).to_be_hidden()
        page.locator('#markdown-preview-button').click()
        expect(page.locator('#markdown-preview')).to_contain_text('Measurements with x at least three')
        expect(page.locator('#markdown-preview')).to_contain_text('Exclude x below three')
        page.locator('#markdown-preview').get_by_role('link', name='code/notebooks/analysis.ipynb', exact=True).click()
        page.wait_for_function('path => active === path', arg=str(notebook_path))
        check_toolbar('#toolbar')
        expect(page.locator('#nb-reload')).to_be_visible()
        page.locator('#cell-' + data_cell).get_by_role('button', name='Open cell history', exact=True).last.click()
        event = page.locator('.cell-history-event[data-event-kind="dataset"]')
        expect(event).to_contain_text('Exclude x below three')
        expect(event.get_by_role('button', name=str(processed), exact=True)).to_be_visible()
        page.evaluate('closeCellHistory()')
        report_tab.click()
        output = root / 'results/outputs/figure.html'
        exported = subprocess.run(nb_cli + ['export-output', cell_id, '--file', str(output)],
                                  env=env, cwd=work, capture_output=True, text=True, timeout=30)
        assert exported.returncode == 0, exported.stderr
        current = command('report')
        updated = work / 'updated.html'
        deck = re.sub(r'<div class="figure-slot">.*?</div>', lambda _: output.read_text(),
                      current['html'], count=1, flags=re.S)
        deck = deck.replace('Lead with the finding supported by the figure', 'Synthetic example')
        updated.write_text(deck)
        command('report', '--file', str(updated), '--revision', current['revision'])
        plot = frame.frame_locator('.gusnb-viz-frame')
        expect(plot.locator('svg .bar')).to_have_count(3, timeout=15000)
        expect(frame.get_by_role('heading', name='Synthetic example')).to_be_visible()
        expect(frame.locator('.figure-slot')).to_have_count(0)
        figure = frame.locator('.gusnb-viz').bounding_box()
        commentary = frame.locator('.figure-text aside').bounding_box()
        assert figure['x'] + figure['width'] <= commentary['x'] + 1
        expect(page.locator('#project-review')).to_have_count(0)
        expect(page.locator('#project-history-back')).to_have_count(0)
        assert 'runs' not in command('context')
        assert not (root / 'results/runs').exists()
        assert not (root / 'results/reports/views').exists()
        assert not (root / 'data/.gusnotebook/audit/artifacts').exists()
        expect(page.locator('#text-editor')).not_to_be_visible()
        plot.locator('svg').click(position={'x':10, 'y':10})
        controls = frame.locator('[data-gusnotebook-runtime="viz-controls"]')
        controls.get_by_role('button', name='Source', exact=True).click()
        controls.get_by_role('button', name='Open notebook code', exact=True).click()
        page.wait_for_function('p => active === p', arg=str(notebook_path))
        notebook = json.loads(notebook_path.read_text())
        assert 'random.Random(7)' in ''.join(notebook['cells'][1]['source'])
        assert 'd3.select' in ''.join(notebook['cells'][1]['source'])
        assert notebook['metadata']['kernelspec']['notebook_python'] == project['environment']['python']
        assert notebook['cells'][1]['outputs'][0]['data']['text/html']

        # The existing Git panel versions source and notebooks, with no run-ID UI.
        page.locator('#sidebar-git').click()
        page.wait_for_function('p => gitState?.root === p', arg=str(root))
        assert (root / '.git').is_dir()
        for key, value in [('user.name', 'Notebook Test'), ('user.email', 'notebook-test@example.invalid')]:
            subprocess.run(['git', '-C', str(root), 'config', key, value], check=True)
        (root / 'code/tests/test_example.py').write_text('def test_example(): pass\n')
        tracked = ['.gitignore', 'code']
        page.evaluate('files => gitAction("stage", files)', tracked)
        page.wait_for_function('gitState?.operation?.action === "stage" && gitState.operation.state === "done"')
        page.locator('#git-message').fill('Add synthetic D3 figure with notebook source')
        page.locator('#git-commit-button').click()
        page.wait_for_function('gitState?.operation?.action === "commit" && gitState.operation.state === "done"')
        listing = subprocess.check_output(['git', '-C', str(root), 'ls-files'], text=True).splitlines()
        assert 'code/notebooks/analysis.ipynb' in listing and 'code/uv.lock' in listing, listing
        assert all(name == '.gitignore' or name.startswith('code/') for name in listing), listing
        assert 'code/tests/test_example.py' not in listing, listing
        assert not any(name.startswith(('data/', 'results/', 'environment/', 'audit/')) for name in listing), listing
        committed = subprocess.check_output(['git', '-C', str(root), 'show', 'HEAD:code/notebooks/analysis.ipynb'], text=True)
        assert 'd3.select' in committed and 'gusnotebook_history' in committed
        report_tab.click()
        expect(plot.locator('svg .bar')).to_have_count(3)
        # Tab selection is persisted with the normal workspace's 100 ms debounce.
        page.wait_for_function('activeTimers.size === 0')
        page.wait_for_timeout(250)
        page.screenshot(path='/tmp/gusnb-normal-workspace.png')
        # Reattach the same terminal and restore the ordinary tabs on reload.
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function("booted && active?.endsWith('/reports/deck.html')")
        check_toolbar('#textpane .thead')
        page.wait_for_function("id => terms.some(t => t.id === id)", arg=terminal_id)
        expect(plot.locator('svg .bar')).to_have_count(3)
        page.evaluate('AppAppearance.toggle()')
        expect(page.locator('#agent-pane .term-host.on')).to_be_visible()
        page.evaluate("openTerminalClipboard(findTerm(activeTerm), 'paste')")
        expect(page.get_by_label('Terminal text', exact=True)).to_be_visible()
        page.evaluate('closeTerminalClipboard(false)')
        # The optional + shortcut is a small setup dialog, not another workspace.
        page.locator('#tab-new').click()
        page.get_by_role('menuitem', name='Project', exact=True).click()
        expect(page.locator('#project-create-back')).to_be_visible()
        page.locator('#project-existing').select_option(pid)
        page.get_by_role('button', name='Open project', exact=True).click()
        expect(page.locator('#project-create-back')).not_to_be_visible()
        expect(page.locator('#html-preview-frame')).to_be_visible()

        # A separate question can run shared Python logic in a named notebook,
        # using the same uv environment and retaining its own output provenance.
        default_before = notebook_path.read_bytes()
        module = root / 'code/src/project_analysis/cohorts.py'
        module.write_text('def select_cohort(frame, minimum_x):\n'
                          '    return frame.loc[frame["x"] >= minimum_x].copy()\n')
        named_notebook = root / 'code/notebooks/cohort_characterization.ipynb'
        named_cli = [cli, '-n', str(named_notebook)]
        for args in ([cli, 'open', str(named_notebook)],
                     named_cli + ['env', project['environment']['python']]):
            result = subprocess.run(args, env=env, cwd=work, capture_output=True, text=True, timeout=60)
            assert result.returncode == 0, result.stderr
        reusable = ('import sys\n'
                    f'sys.path.insert(0, {str(root / "code/src")!r})\n'
                    'import pandas as pd\n'
                    'from project_analysis.cohorts import select_cohort\n'
                    'from IPython.display import HTML, display\n'
                    f'raw = pd.read_csv({str(source)!r})\n'
                    'cohort = select_cohort(raw, minimum_x=3)\n'
                    'display(HTML(f"<p>Cohort size: {len(cohort)}</p>"))\n')
        added = subprocess.run(named_cli + ['add', '-'], env=env, cwd=work, input=reusable,
                               capture_output=True, text=True, timeout=60)
        assert added.returncode == 0, added.stderr
        named_cell = re.search(r'added code cell (\S+)', added.stdout).group(1)
        saved = json.loads(named_notebook.read_text())
        executed = next(cell for cell in saved['cells'] if cell['id'] == named_cell)
        assert saved['metadata']['kernelspec']['notebook_python'] == project['environment']['python']
        assert 'Cohort size: 4' in ''.join(executed['outputs'][0]['data']['text/html'])
        assert 'gusnotebook_history' in executed['metadata']
        assert notebook_path.read_bytes() == default_before
        assert command('context')['notebooks'] == {
            'analysis': str(notebook_path), 'cohort_characterization': str(named_notebook)}
        named_output = root / 'results/outputs/cohort.html'
        exported = subprocess.run(named_cli + ['export-output', named_cell, '--file', str(named_output)],
                                  env=env, cwd=work, capture_output=True, text=True, timeout=30)
        assert exported.returncode == 0, exported.stderr
        assert f'data-gusnb-notebook="{named_notebook}"' in named_output.read_text()
        assert f'data-gusnb-cell-id="{named_cell}"' in named_output.read_text()
        # Refresh through the ordinary project view, then select the new notebook.
        page.evaluate('id => ProjectWorkspace.openProject(id)', pid)
        open_project_file(named_notebook)
        page.wait_for_function('path => active === path', arg=str(named_notebook))
        expect(page.locator('#cell-' + named_cell).frame_locator('iframe[data-output-frame]')
               .locator('body')).to_contain_text('Cohort size: 4')
        check_toolbar('#toolbar')
        report_tab.click()

        # New chats use the current directory, independent of the active tab.
        # Substitute real shell PTYs at the HTTP boundary: no model login/calls.
        launches = []
        def launch_as_shell(route):
            if route.request.method == 'POST':
                body = route.request.post_data_json
                launches.append(body)
                route.continue_(post_data=json.dumps({**body, 'kind':'shell'}))
            else:
                route.continue_()
        page.route('**/api/terminals*', launch_as_shell)
        page.evaluate('folder => browse(folder)', str(work))
        previous = page.evaluate('activeTerm')
        page.click('#new-chat')
        page.click('#agent-menu [data-action=new][data-kind=claude]')
        page.wait_for_function('previous => activeTerm !== previous', arg=previous)
        ordinary_id = page.evaluate('activeTerm')
        assert 'project' not in launches[-1]
        assert page.evaluate('findTerm(activeTerm).project') is None
        page.evaluate('folder => browse(folder)', str(root/'code/notebooks'))
        for kind, label in [('claude','Claude'), ('codex','Codex')]:
            previous = page.evaluate('activeTerm')
            page.click('#new-chat')
            page.click(f'#agent-menu [data-action=new][data-kind={kind}]')
            page.wait_for_function('previous => activeTerm !== previous', arg=previous)
            assert launches[-1]['kind'] == kind and 'project' not in launches[-1]
            assert page.evaluate('findTerm(activeTerm).project') == pid
            assert page.evaluate('findTerm(activeTerm).cwd') == str(root/'code/notebooks')
        page.unroute('**/api/terminals*', launch_as_shell)

        # Run the actual provider-neutral prompt hook with each terminal identity.
        # The ordinary one must not inherit the selected project's instructions.
        hook = work / 'agent-hook.sh'
        hook.write_text(FOCUS_HOOK.format(nb=shlex.quote(cli), url=shlex.quote(url.rstrip('/')),
                                         python=shlex.quote(sys.executable),
                                         context=shlex.quote(FOCUS_CONTEXT.format(nb=shlex.quote(cli)))))
        for tid, expected in [(ordinary_id, False), (terminal_id, True)]:
            result = subprocess.run(['/bin/sh', str(hook)], input='{"prompt":"Check the selected document"}',
                                    text=True, capture_output=True, timeout=20, env={**env,'NB_TERMINAL':tid},
                                    cwd=root if expected else work)
            assert result.returncode == 0, result.stderr
            output = json.loads(result.stdout)['hookSpecificOutput']
            assert output['hookEventName'] == 'UserPromptSubmit'
            assert 'html-slide-deck' in output['additionalContext']
            assert 'd3-visualization' in output['additionalContext']
            assert len(output['additionalContext']) < 2200
            assert ('project-notebooks' in output['additionalContext']) == expected
            assert ('gusnb project rules' in output['additionalContext']) == expected
            assert 'Git paths relative' not in output['additionalContext']

        # A request from an ordinary notebook is never pasted into another
        # project's selected agent. Keep the PTY write stubbed for this check.
        outside = work / 'ordinary.ipynb'
        page.evaluate('path => openFile(path)', str(outside))
        page.wait_for_function('path => active === path', arg=str(outside))
        check_toolbar('#toolbar')
        sent = page.evaluate('''async ids => {
          const projectAgent = findTerm(ids.project), ordinary = findTerm(ids.ordinary);
          projectAgent.kind = 'codex'; ordinary.kind = 'claude';
          await waitForTermSocket(projectAgent); await waitForTermSocket(ordinary);
          const writes = [];
          const projectSend = projectAgent.ws.send, ordinarySend = ordinary.ws.send;
          projectAgent.ws.send = text => writes.push({id:projectAgent.id, text});
          ordinary.ws.send = text => writes.push({id:ordinary.id, text});
          try {
            focusTerm(projectAgent.id);
            const chosen = await sendPromptToAgent('Describe this notebook');
            return {chosen:chosen.id, writes};
          } finally { projectAgent.ws.send = projectSend; ordinary.ws.send = ordinarySend; }
        }''', {'project':terminal_id, 'ordinary':ordinary_id})
        assert sent['chosen'] == ordinary_id
        assert any(item['id'] == ordinary_id and 'Describe this notebook' in item['text'] for item in sent['writes'])
        assert not any(item['id'] == terminal_id and 'Describe this notebook' in item['text'] for item in sent['writes'])

        # The setup dialog accepts the same titles as the terminal.
        page.locator('#tab-new').click()
        page.get_by_role('menuitem', name='Project', exact=True).click()
        page.locator('#project-location').fill(str(work))
        page.locator('#project-name').fill('DNA Study-02')
        page.get_by_role('button', name='Create project', exact=True).click()
        expect(page.locator('#project-create-back')).not_to_be_visible()
        expect(frame.get_by_role('heading', name='DNA Study-02', exact=True)).to_be_visible()
        assert (work / 'DNA Study-02/code/notebooks/analysis.ipynb').is_file()
        check_toolbar('#textpane .thead')
        page.set_viewport_size({'width': 320, 'height': 640})
        for name in ('#html-zoom-reset', '#html-pan-toggle', '#text-save', '#text-reload'):
            expect(page.locator(name)).to_be_in_viewport(ratio=1)
        page.locator('#tabs .tab[data-path$="/DNA Study-02/code/notebooks/analysis.ipynb"] .tn').tap()
        expect(page.locator('#run-selected')).to_be_in_viewport(ratio=1)
        for label in ('Add code cell', 'Add Markdown cell'):
            action = page.get_by_role('button', name=label, exact=True)
            expect(action).to_be_in_viewport(ratio=1)
            assert action.bounding_box()['y'] == page.locator('#run-selected').bounding_box()['y']
        assert page.locator('#kernel-stop').bounding_box()['y'] == page.locator('#nb-reload').bounding_box()['y']
        check_toolbar('#toolbar')
        assert not errors, errors
        browser.close()
    print('Normal workspace project workflow passed')


if __name__ == '__main__':
    main()
