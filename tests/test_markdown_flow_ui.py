"""Real caret motion and native block editing in rendered Markdown."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from ui_server import authenticate_browser, launch_browser, rerun_isolated


def exercise(browser, engine, url, work):
    file = work / (engine + '-flow.md')
    original = ('# Notes\n\nAlpha\n\nBeta **bold** and [link](details.md)\n\nGamma\n\n'
                '- First\n- Second\n\n'
                '~~~python\nprint(42)\n~~~\n\nAfter code\n')
    file.write_text(original)
    page = browser.new_page(viewport={'width': 1400, 'height': 920})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    authenticate_browser(page.context, url)
    page.goto(url, wait_until='domcontentloaded')
    page.wait_for_function('booted')
    page.evaluate('path => openFile(path).then(() => true)', str(file))
    content = page.locator('#markdown-preview .markdown-content')
    source = page.locator('#text-editor')
    expect(content).to_be_editable()
    expect(content.locator('p[contenteditable],h1[contenteditable],li[contenteditable]')).to_have_count(0)
    expect(source).to_be_hidden()

    def caret(selector, index, offset):
        content.locator(selector).nth(index).evaluate("""(node, offset) => {
            node.closest('.markdown-content').focus();
            getSelection().collapse(node.firstChild, offset);
        }""", offset)

    def position():
        return page.evaluate("""() => {
            const s = getSelection(), p = s.focusNode.parentElement.closest('p');
            return [p?.textContent, s.focusOffset];
        }""")

    press = page.keyboard.press
    caret('p', 0, 5)
    press('ArrowRight')
    assert position() == ['Beta bold and link', 0]
    press('ArrowLeft')
    assert position() == ['Alpha', 5]
    press('ArrowDown')
    assert position()[0] == 'Beta bold and link'
    press('ArrowUp')
    assert position()[0] == 'Alpha'
    assert source.input_value() == original

    caret('p', 1, 0)
    press('Backspace')
    merged = original.replace('Alpha\n\nBeta', 'AlphaBeta')
    assert source.input_value() == merged
    expect(content.locator('p').first).to_have_text('AlphaBeta bold and link')
    press('ControlOrMeta+z')
    assert source.input_value() == original
    caret('p', 0, 5)
    press('Delete')
    assert source.input_value() == merged
    press('Enter')
    assert source.input_value() == original

    # A cross-paragraph selection may be commented on, replaced and undone.
    caret('p', 0, 2)
    page.keyboard.down('Shift')
    for _ in range(6):
        press('ArrowRight')
    page.keyboard.up('Shift')
    expect(page.locator('#comment-open')).to_be_visible()
    page.keyboard.insert_text('X')
    assert source.input_value() == original.replace('Alpha\n\nBeta', 'AlXta'), source.input_value()
    press('ControlOrMeta+z')
    assert source.input_value() == original

    caret('strong', 0, 2)
    press('Enter')
    assert source.input_value() == original.replace('**bold**', '**bo**\n\n**ld**')
    press('ControlOrMeta+z')
    assert source.input_value() == original

    # Leaving a list must keep both halves, even when followed by a code fence.
    for index, item, after in ((0, 'First', '\n- Second'), (1, 'Second', '\n\n~~~')):
        caret('li', index, len(item))
        press('Enter')
        press('Enter')
        page.keyboard.insert_text('Between')
        expected = original.replace(item + after, item + '\n\nBetween\n\n' + after.lstrip())
        assert source.input_value() == expected, source.input_value()
        for _ in range(3):
            press('ControlOrMeta+z')
        assert source.input_value() == original

    caret('li', 1, 0)
    press('Backspace')
    expected = original.replace('First\n- Second', 'FirstSecond')
    assert source.input_value() == expected
    # Don't absorb the code fence or its Copy controls into the next paragraph.
    caret('p', 3, 0)
    press('Backspace')
    assert source.input_value() == expected
    expect(content.locator('pre code')).to_have_text('print(42)')
    caret('p', 1, 0)
    press('Backspace')
    page.keyboard.insert_text(' ')
    expected = expected.replace('Alpha\n\nBeta', 'Alpha Beta')
    assert source.input_value() == expected
    assert file.read_text() == original
    press('ControlOrMeta+s')
    expect(page.locator('#text-status')).to_have_text('saved')
    assert file.read_text() == expected
    page.click('#markdown-source-button')
    expect(source).to_have_value(expected)
    page.click('#markdown-preview-button')
    expect(content.locator('p').first).to_have_text('Alpha Beta bold and link')
    expect(content.locator('li')).to_have_count(1)
    assert not errors, errors
    page.close()
    print('PASS', engine, 'Markdown navigation, split, merge, selection, undo and exact save', flush=True)


def main():
    rerun_isolated(__file__)
    url = os.environ['GUSNOTEBOOK_TEST_URL']
    work = Path(os.environ['GUSNOTEBOOK_TEST_ROOT']).resolve() / 'work'
    with sync_playwright() as p:
        for engine in ('chromium', 'webkit'):
            if engine == 'webkit' and not Path(p.webkit.executable_path).exists():
                continue
            browser = launch_browser(p) if engine == 'chromium' else p.webkit.launch()
            exercise(browser, engine, url, work)
            browser.close()


if __name__ == '__main__':
    main()
