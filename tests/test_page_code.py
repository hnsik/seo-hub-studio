from tempfile import TemporaryDirectory
from unittest import TestCase

from backup import make_backup, restore_backup
from page_code import css_error
from pages import change_page
from presets import block, project
from render import site_files
from responsive import clean_layout
from storage import Store


class PageCodeTests(TestCase):
    def test_css_validation_disallows_network_resources_and_guards_style_element(self):
        self.assertEqual(css_error('@media (max-width: 599px){.note{color:#abcdef}}'), '')
        for code in ('@import "theme.css";', '@media all { @import "theme.css"; }',
                     'p{background:url(https://example.org/a)}', 'p{background:image-set("cover.jpg" 1x)}',
                     r'p{background:u\72l("cover.jpg")}'):
            with self.subTest(code=code):
                self.assertTrue(css_error(code))
        site = project('Page code', '', '#112233', '#654880', [block('hero', 'Visual content')])
        html = '<p id="safe">Local addition</p><script>htmlShouldNeverExecute()</script>'
        css = 'p::after{content:"</style><script>no_script()</script>"}'
        site['page_code'] = dict(html=html, css=css, js='jsShouldNeverExport()')
        with TemporaryDirectory() as directory:
            store = Store(directory)
            saved = store.create(site)
            content = site_files(saved, store.assets)['index.html']
            self.assertIn(b'<p id="safe">Local addition</p>', content)
            self.assertNotIn(b'htmlShouldNeverExecute', content)
            self.assertNotIn(b'jsShouldNeverExport', content)
            self.assertNotIn(b'</style><script>no_script()', content)

    def test_code_is_page_scoped_and_survives_duplication_and_backup(self):
        with TemporaryDirectory() as original, TemporaryDirectory() as restored:
            source = Store(original)
            target = Store(restored)
            site = project('Page code', '', '#112233', '#654880', [block('hero', 'Visual content')])
            extra = dict(slug='extra', name='Extra', title='Extra', description='', lang='en',
                         blocks=[block('hero', 'Another page')],
                         page_code=dict(html='<p>Only extra</p>', css='p{color:red}', js='labelSandbox()'))
            saved = source.create(dict(site, pages=[extra]))
            copied = change_page(source, dict(id=saved['id'], revision=saved['revision'], action='duplicate',
                                             name='Repeated', slug='repeated', **{'from': 'extra'}))
            revived = restore_backup(make_backup(copied, source.assets), target)
            self.assertEqual([row['page_code'] for row in revived['pages']], [extra['page_code']] * 2)
            files = site_files(revived, target.assets)
            self.assertNotIn(b'Only extra', files['index.html'])
            self.assertIn(b'Only extra', files['extra.html'])
            self.assertIn(b'Only extra', files['repeated.html'])

    def test_ranges_reject_inconsistent_dimension_constraints(self):
        for settings in ({'min_width': 450, 'max_width': 250}, {'min_height': 500, 'max_height': 400},
                         {'height': -1}, {'width': 120}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                clean_layout({'mobile': settings})
