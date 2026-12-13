"""Plotting is a selectable skill. Upgrades preserve user edits."""

import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gusnotebook import llm, skills, terminals


class PlottingInstructionsTests(unittest.TestCase):
    def test_no_plotting_in_agent_startup(self):
        with patch.object(llm, 'load_settings', return_value={}), \
                patch.object(terminals, 'focus_hook_file', return_value=None):
            self.assertIsNone(terminals.system_prompt_file())
            self.assertFalse(any(arg.startswith('developer_instructions=') for arg in terminals.codex_args()))

    def test_explicit_alternative_and_workspace_instructions_are_kept(self):
        with patch.object(llm, 'load_settings', return_value={'claude_instructions': 'Label axes in seconds.'}):
            prompt = terminals.standing_instructions('Use Matplotlib for this notebook.')
        self.assertNotIn('D3', prompt)
        self.assertIn('Label axes in seconds.', prompt)
        self.assertIn('Use Matplotlib for this notebook.', prompt)

    def test_inline_generation_uses_only_selected_guidance_and_user_override(self):
        client = Mock()
        client.chat.completions.create.return_value = Mock(
            choices=[Mock(message=Mock(content='print(1)'))], usage=None)
        with patch.object(llm, 'load_settings', return_value={'inline_llm_model': 'test'}), \
                patch.object(llm, 'client', return_value=client):
            llm.generate('Plot this.')
            messages = client.chat.completions.create.call_args.kwargs['messages']
            self.assertNotIn('D3', messages[0]['content'])
            llm.generate('Plot this with Matplotlib.', skill_context='Use D3 unless explicitly overridden.')
        messages = client.chat.completions.create.call_args.kwargs['messages']
        self.assertIn('Use D3 unless explicitly overridden.', messages[0]['content'])
        self.assertIn('Plot this with Matplotlib.', messages[1]['content'])

    def test_example_is_executable_and_escapes_script_terminators(self):
        output = []
        example = (skills.BUNDLED_DIR / 'd3-visualization/SKILL.md').read_text()
        code = skills.code_of(example).replace('"label": "A"', '"label": "</script><script>bad()</script>"')
        with patch('IPython.display.display', side_effect=output.append):
            exec(code, {})
        self.assertEqual(len(output), 1)
        html = output[0].data
        self.assertEqual(html.count('</script>'), 1)
        self.assertIn(r'\u003c/script>', html)


class PlottingStarterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        for name, value in {'PLUGIN_DIR': root, 'SKILLS_DIR': root / 'skills',
                            'MANIFEST': root / '.claude-plugin/plugin.json'}.items():
            p = patch.object(skills, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_new_install_uses_editable_bundles(self):
        skills.install_starters()
        self.assertIn('window.d3', skills.get('d3-visualization')['body'])
        self.assertIn('import pandas', skills.get('csv-peek')['code'])
        self.assertEqual(skills.install_starters(), [])

    def test_untouched_legacy_starter_and_selection_are_upgraded(self):
        original = skills.save('plot-defaults', 'Default chart', 'Original starter')
        digest = hashlib.sha256(Path(original['path']).read_bytes()).hexdigest()
        store = Mock()
        with patch.object(skills, '_PLOT_DEFAULTS', {digest}):
            skills.install_starters(store)
            skills.install_starters(store)
        self.assertIn('window.d3', skills.get('d3-visualization')['body'])
        self.assertFalse(Path(original['path']).exists())
        store.replace_skill.assert_called_once_with('plot-defaults', 'd3-visualization')

    def test_existing_library_gets_new_skills_once_and_custom_files_are_preserved(self):
        original = skills.save('plot-defaults', 'Custom figure defaults', 'Use our house palette.')
        deck = skills.save('html-slide-deck', 'My slides', 'My existing template')
        skills.install_starters()
        self.assertEqual(skills.get('plot-defaults'), original)
        self.assertEqual(skills.get('html-slide-deck'), deck)
        self.assertNotIn('csv-peek', [s['id'] for s in skills.all_skills()])
        skills.delete('d3-visualization')
        skills.save('My reports', '', 'My instructions', sid='project-report')
        skills.install_starters()
        ids = [s['id'] for s in skills.all_skills()]
        self.assertIn('project-notebooks', ids)
        self.assertIn('my-reports', ids)
        self.assertNotIn('project-report', ids)
        self.assertNotIn('d3-visualization', ids)


if __name__ == '__main__':
    unittest.main()
