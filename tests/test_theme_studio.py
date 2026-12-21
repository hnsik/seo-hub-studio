from base64 import b64encode
from copy import deepcopy
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from app import make_server
import bulk_styles
from render import site_files
from storage import Conflict, clean
import theme_studio as themes


class ThemeStudioTests(TestCase):
    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.store = self.enterContext(make_server(self.root)).store
        self.a, self.b = self.store.list()[:2]
        self.data = dict(project=self.a, provider='local', game='Sky', palette='#ff0000 #22ff12 #ffe343')
        self.result = themes.generate(self.store, self.data)
        self.theme = self.result['theme']

    def test_palette_contrast_motion_and_export(self):
        for color in ['#ffffff', '#000000', '#ea8810', '#00ff00', '#125da9']:
            proposal = themes.generate(self.store, dict(self.data, palette=color))
            self.assertGreaterEqual(min(proposal['ratios'].values()), 4.5)
            self.assertEqual(proposal, themes.generate(self.store, dict(self.data, palette=color)))
        project = self.store.get(self.a['id'])
        project['theme_style'] = {'device_colors': {'mobile': {'background_color': '#002233'}}}
        candidate = themes.styled(project, self.theme)
        self.assertEqual(candidate['theme_style']['device_colors'], project['theme_style']['device_colors'])
        self.assertEqual(candidate['blocks'], project['blocks'])
        html = site_files(candidate, self.store.assets)['index.html']
        for token in ['card', 'gradient', 'accent', 'text', 'paragraph']:
            self.assertIn(self.theme[token].encode(), html)
        self.assertIn(b'prefers-reduced-motion:no-preference', html)
        self.assertIn(b'studioThemeIn', html)
        self.assertEqual(candidate, clean(candidate))

    def test_only_colors_go_to_cloud_and_broken_or_unsafe_themes_are_rejected(self):
        image = BytesIO()
        Image.new('RGB', (32, 24), (50, 80, 125)).save(image, 'PNG')
        payload = dict(project=self.a, image=b64encode(image.getvalue()).decode(), goal='Test',
                       provider='openai', model='example', key='test-key')
        with patch('ai_content.generate', return_value=json.dumps(self.theme)) as generate:
            with self.assertRaises(ValueError):
                themes.generate(self.store, payload)
            generate.assert_not_called()
            generated = themes.generate(self.store, dict(payload, confirmed=True))
            self.assertEqual(generated['theme'], self.theme)
            self.assertTrue(generated['palette'])
            self.assertNotIn(payload['image'], str(generate.call_args))
            self.assertEqual(json.loads(generate.call_args.args[-1])['palette'], generated['palette'])
            generate.return_value = 'not json'
            with self.assertRaises(ValueError):
                themes.generate(self.store, dict(payload, confirmed=True))
        for change in [dict(card='url(x)'), dict(font='url(x)'), dict(gradient='#ffffff'),
                       dict(accent='#fffafe'), dict(effect='bad'), dict(radius=True), dict(extra=True)]:
            with self.assertRaises(ValueError):
                themes.validate(dict(self.theme, **change))
        candidate = themes.styled(self.store.get(self.a['id']), self.theme)
        candidate['theme_style']['decoration']['shadow'] = 'url(x)'
        with self.assertRaises(ValueError):
            clean(candidate)

    def test_preset_survives_restart_and_confirmed_batch_creates_backups(self):
        with self.store.connect() as db:
            preset = themes.save(db, dict(name='Ocean', theme=self.theme))
        with make_server(self.root) as reopened, reopened.store.connect() as db:
            self.assertEqual(themes.presets(db), [preset])
        options = dict(projects=[self.a, self.b], theme=preset['theme'])
        self.assertEqual(len(themes.preview(self.store, options)), 2)
        with self.assertRaises(ValueError):
            themes.apply(self.store, options)
        records = themes.apply(self.store, dict(options, confirmed=True))
        self.assertEqual(len(records), 2)
        for project in (self.a, self.b):
            saved = self.store.get(project['id'])
            self.assertEqual(saved['revision'], project['revision']+1)
            self.assertEqual(saved['accent'], self.theme['accent'])
        with self.store.connect() as db:
            self.assertEqual(bulk_styles.backups(db, 0)['total'], 2)

    def test_batch_conflict_leaves_all_other_projects_unchanged(self):
        original = self.store.get(self.a['id'])
        changed = deepcopy(self.store.get(self.b['id']))
        changed['name'] = 'Updated'
        self.store.save(self.b['id'], changed, self.b['revision'])
        with self.assertRaises(Conflict):
            themes.apply(self.store, dict(projects=[self.a, self.b], theme=self.theme, confirmed=True))
        self.assertEqual(self.store.get(self.a['id']), original)
        with self.store.connect() as db:
            self.assertEqual(bulk_styles.backups(db, 0)['total'], 0)
