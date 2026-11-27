from unittest import TestCase
from unittest.mock import patch

from import_capture import Captures
from import_dynamic import collect_scripts, restore


class DynamicImportTests(TestCase):
    def test_collects_bounded_classic_scripts_from_the_page_origin(self):
        html = '''<script src="/assets/same.js" defer></script>
          <script>window.inline = true;</script>
          <script src="https://other.example/cross.js"></script>
          <script src="//example.org:444/alternate-port.js"></script>
          <script type="application/json">{"payload":"data"}</script>
          <script type="module" src="/module.js"></script>
          <template><script>window.never = true;</script></template>
          <script src="/assets/same.js#duplicate"></script>'''
        source = 'https://example.org/article'
        with patch('importer.fetch_resource', return_value=(b'window.same = true;', 'https://example.org/assets/same.js',
                                                            'utf-8')) as fetch:
            scripts, skipped = collect_scripts(html, source)
        self.assertEqual(scripts, ['window.inline = true;', 'window.same = true;', 'window.same = true;'])
        self.assertEqual(skipped, 3)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(fetch.call_args.args[0], 'https://example.org/assets/same.js')
        self.assertTrue(fetch.call_args.kwargs['same_origin'])

    def test_local_file_loads_only_its_inline_scripts(self):
        html = '<script src="https://other.example/page.js"></script><script>window.local = true;</script>'
        with patch('importer.fetch_resource') as fetch:
            self.assertEqual(collect_scripts(html, ''), (['window.local = true;'], 1))
        fetch.assert_not_called()

    def test_dynamic_import_is_opt_in_and_can_fall_back_to_the_source(self):
        html = '<h1>Static title</h1><script>while (true) {}</script>'
        with patch('import_dynamic.restore') as run:
            captures = Captures()
            token = captures.start({}, html_file=html.encode())
            self.assertEqual(captures.get(token).html, html)
            run.assert_not_called()
        with (patch('import_dynamic.browser_program', return_value='test-browser'),
              patch('import_dynamic.run_worker', return_value={'timeout': True})):
            result, count, warnings = restore(html, 'https://example.org/')
        self.assertEqual((result, count), (html, 0))
        self.assertIn('Истекло время', warnings[0])
