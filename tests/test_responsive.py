from pathlib import Path
import unittest

from presets import presets
from render import mobile_audit, render
from storage import clean

class ResponsiveTests(unittest.TestCase):
    def setUp(self):
        self.project = presets()[0]
        self.assets = Path('web/assets')

    def test_legacy_project_omits_empty_layout(self):
        self.project['blocks'][1]['layout'] = {'mobile': {'hidden': False, 'padding': None, 'align': ''}}
        project = clean(self.project)
        self.assertNotIn('layout', project['blocks'][1])

    def test_settings_emit_only_targeted_media_query(self):
        block = self.project['blocks'][1]
        block['layout'] = {'mobile': {'hidden': True, 'padding': 0, 'align': 'center'}}
        project = clean(self.project)
        html, _ = render(project, self.assets)
        self.assertIn('@media (max-width: 599px)', html)
        self.assertNotIn('@media (min-width: 1024px)', html)
        self.assertIn(f'data-block="{block["id"]}"', html)
        self.assertIn('padding-block:0px', html)
        self.assertFalse(mobile_audit(project, self.assets)[0][1])

    def test_untrusted_layout_is_rejected(self):
        for layout in ({'mobile': {'padding': '0;display:none'}}, {'wide': {'hidden': True}},
                       {'mobile': {'align': 'left}body{display:none'}}, {'tablet': {'padding': True}}):
            with self.subTest(layout=layout):
                self.project['blocks'][1]['layout'] = layout
                with self.assertRaises(ValueError):
                    clean(self.project)
