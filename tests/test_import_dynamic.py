from unittest import TestCase
from unittest.mock import patch

from import_capture import Captures
from import_dynamic import collect_scripts, restore


class DynamicImportTests(TestCase):
    def test_collects_bounded_scripts_and_modules_from_the_page_origin_in_order(self):
        html = '''<script src="/assets/same.js" defer></script>
          <script>window.inline = true;</script>
          <script src="https://other.example/cross.js"></script>
          <script src="//example.org:444/alternate-port.js"></script>
          <script type="application/json">{"payload":"data"}</script>
          <script type="module" src="/module.js"></script>
          <script type="module" src="/module.js#duplicate"></script>
          <script nomodule>window.legacy = true;</script>
          <template><script>window.never = true;</script></template>
          <script src="/assets/same.js#duplicate"></script>'''
        source = 'https://example.org/article'
        with patch('importer.fetch_resource', side_effect=[
                (b'window.same = true;', 'https://example.org/assets/same.js', 'utf-8'),
                (b'export const module = true;', 'https://example.org/module.js', 'utf-8')]) as fetch:
            scripts, skipped = collect_scripts(html, source)
        self.assertEqual([(entry['code'], entry['module']) for entry in scripts], [
            ('window.inline = true;', False), ('window.same = true;', False),
            ('window.same = true;', False), ('export const module = true;', True)])
        self.assertEqual(skipped, 3)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ['https://example.org/assets/same.js', 'https://example.org/module.js'])
        self.assertTrue(all(call.kwargs['same_origin'] for call in fetch.call_args_list))

    def test_local_file_loads_only_its_inline_scripts(self):
        html = '<script src="https://other.example/page.js"></script><script>window.local = true;</script>'
        with patch('importer.fetch_resource') as fetch:
            self.assertEqual(collect_scripts(html, ''), ([{'code': 'window.local = true;', 'module': False}], 1))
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
