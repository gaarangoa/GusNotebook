"""A reusable named environment across sessions, with real uv, CLI and notebook checks."""

import json
import os
from pathlib import Path
import subprocess
import sys

from playwright.sync_api import expect, sync_playwright
from ui_server import authenticate_browser, launch_browser, rerun_isolated


def main():
    rerun_isolated(__file__)
    url = os.environ["GUSNOTEBOOK_TEST_URL"]
    root = Path(os.environ["GUSNOTEBOOK_TEST_ROOT"]).resolve()
    home = root / "Python environments"
    home.mkdir()
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page(viewport={"width": 1320, "height": 860})
        authenticate_browser(page.context, url)
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.set_default_timeout(10000)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("booted && activeTab()?.python")
        notebook, sid = page.evaluate("[active,currentSession]")
        def cli(*args, stdin=None):
            return subprocess.check_output([sys.executable, "-m", "gusnotebook.cli", "-n", notebook, *args],
                input=stdin, env=dict(os.environ, NB_SESSION=sid, NB_TERMINAL=""), text=True)
        page.click("#sidebar-environments")
        expect(page.locator("#environment-list")).to_contain_text("No environments yet")
        page.click("#environment-directory")
        expect(page.locator("#environment-home")).to_have_value(str(root / "state/environments"))
        page.click("#environment-home-browse")
        page.fill("#dirpick-manual", str(home))
        page.click("#dirpick-ok")
        page.click("#environment-save")
        expect(page.locator("#environment-root")).to_have_attribute("title", str(home))
        page.click("#environment-add")
        expect(page.locator("#environment-location")).to_have_value(str(home))
        page.fill("#environment-name", "Analysis")
        page.fill("#environment-description", "Time series and charts")
        page.fill("#environment-requirements", "packaging")
        page.click("#environment-submit")
        page.wait_for_function("environmentState.job?.status === 'ready'", timeout=90000)
        python = page.evaluate("environmentState.info.python")
        assert Path(python).parent.parent == home / "Analysis"
        page.keyboard.press("Escape")
        expect(page.locator("#environment-list")).to_contain_text("Time series and charts")
        page.click("#environment-add")
        page.click("#environment-existing-tab")
        page.fill("#environment-alias", "Notebook tools")
        page.fill("#environment-path", sys.executable)
        page.fill("#environment-note", "Inspect tables and documents")
        page.click("#environment-save")
        expect(page.locator("#environment-list")).to_contain_text("Notebook tools")
        page.get_by_role("button", name="Edit Analysis").click()
        page.fill("#environment-alias", "Time series")
        page.click("#environment-save")
        expect(page.locator("#environment-list")).to_contain_text("Time series")
        assert "Time series" in cli("env", "list")
        info = cli("env", "info", "time series", "--filter", "packaging")
        assert "packaging " in info and python in info
        prompt = cli("prompt-context", stdin=json.dumps({"prompt":"Choose a kernel"}))
        assert "gusnb env list" in prompt and "Time series and charts" not in prompt and python not in prompt
        assert python in cli("env", "use", "Time series")
        assert json.loads(Path(notebook).read_text())["metadata"]["kernelspec"]["notebook_python"] == python
        expect(page.locator("#venv-name")).to_have_text("Time series")
        page.screenshot(path="/tmp/GusNotebook-environments.png")
        page.locator("#environments-pane").screenshot(path="/tmp/GusNotebook-environments-sidebar.png")
        page.locator(".env-open").filter(has_text="Time series").click()
        expect(page.locator("#environment-package-info")).to_contain_text(python)
        expect(page.locator("#environment-package-rows")).to_contain_text("ipykernel")
        page.keyboard.press("Escape")
        new = page.evaluate("""async root => (await api('/api/sessions', {method:'POST',
            body:JSON.stringify({name:'Second', root, organization:'free', switch:false})})).id""", str(root))
        page.evaluate("id => switchSession(id)", new)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("booted")
        expect(page.locator("#environment-list")).to_contain_text("Time series")
        page.set_viewport_size({"width":390, "height":800})
        page.wait_for_selector(".phone-layout", state="attached")
        if not page.locator("#environments-pane").is_visible():
            page.click("#sidebar-environments")
        page.get_by_role("button", name="Edit Notebook tools").click()
        expect(page.locator("#environment-alias")).to_have_value("Notebook tools")
        page.screenshot(path="/tmp/GusNotebook-environment-mobile.png", animations="disabled")
        assert page.locator(".environment-modal").evaluate("el => el.scrollWidth <= el.clientWidth")
        page.click("#environment-remove")
        page.click("#ask-ok")
        expect(page.locator("#environment-back")).to_be_hidden()
        expect(page.locator("#environment-list")).not_to_contain_text("Notebook tools")
        assert Path(sys.executable).is_file() and Path(python).is_file()
        assert not errors, errors
        browser.close()
    print("PASS: environment storage, creation, registration, CLI selection, sessions and mobile editing")


if __name__ == "__main__":
    main()
