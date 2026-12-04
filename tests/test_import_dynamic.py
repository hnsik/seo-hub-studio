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
            plan = collect_scripts(html, source)
        self.assertEqual(plan.scripts, [{'code': 'window.inline = true;'}, {'code': 'window.same = true;'},
                                        {'code': 'window.same = true;'}, {'module': '/modules/0.js'}])
        self.assertEqual(plan.modules, {'/modules/0.js': b'\nimport.meta.url = "https://example.org/module.js";\n'
                                                       b'export const module = true;'})
        self.assertEqual((plan.skipped, plan.unavailable), (3, 0))
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ['https://example.org/assets/same.js', 'https://example.org/module.js'])
        self.assertTrue(all(call.kwargs['same_origin'] for call in fetch.call_args_list))

    def test_local_file_loads_only_its_inline_scripts(self):
        html = '<script src="https://other.example/page.js"></script><script>window.local = true;</script>'
        with patch('importer.fetch_resource') as fetch:
            plan = collect_scripts(html, '')
        self.assertEqual((plan.scripts, plan.skipped), ([{'code': 'window.local = true;'}], 1))
        fetch.assert_not_called()

    def test_graph_uses_final_module_paths_and_deduplicates_cycles(self):
        source = 'https://example.org/document'
        root = 'https://example.org/main.js'
        final = 'https://example.org/dist/main.js'
        shared = 'https://example.org/dist/shared.js'
        html = '<script type="module" src="/main.js"></script>'
        with patch('importer.fetch_resource', side_effect=[
                (b'export {text} from "./shared.js"; import("./shared.js");', final, 'utf-8'),
                (b'import "./main.js"; export const text = "bonjour";', shared, 'utf-8')]) as fetch:
            plan = collect_scripts(html, source)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [root, shared])
        self.assertEqual(plan.modules, {
            '/modules/0.js': b'\nimport.meta.url = "https://example.org/dist/main.js";\n'
                             b'export {text} from "/modules/1.js"; import("/modules/1.js");',
            '/modules/1.js': b'\nimport.meta.url = "https://example.org/dist/shared.js";\n'
                             b'import "/modules/0.js"; export const text = "bonjour";',
        })
        self.assertEqual(plan.unavailable, 0)

    def test_graph_ignores_comments_and_strings_and_rejects_unsupported_addresses(self):
        html = '''<script type="module">
        // import './comment.js';
        const note = "import './string.js'";
        import 'bare-package'; import '//other.example/cdn.js'; import(note);
        import './module.js'; import '/last.js';
        </script>'''
        with (patch('import_modules.MAX_MODULES', 2),
              patch('importer.fetch_resource', return_value=(b'export const text = "ok";',
                                                            'https://example.org/module.js', 'utf-8')) as fetch):
            plan = collect_scripts(html, 'https://example.org/')
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], 'https://example.org/module.js')
        self.assertEqual(plan.unavailable, 4)
        body = plan.modules['/modules/0.js']
        self.assertIn(b'import \'./comment.js\'', body)
        self.assertIn(b'import \'./string.js\'', body)
        self.assertIn(b'import(note)', body)
        self.assertEqual(body.count(b'import "/unavailable.js"'), 3)

    def test_graph_resolves_import_map_aliases_and_preserves_inline_document_url(self):
        html = '''<base href="/assets/">
        <script type="importmap">{"imports":{"widget":"./main.js", "kit/":"./lib/", "loud":null}}</script>
        <script type="module">import 'widget'; import 'kit/a.js'; import 'kit/../escape.js'; import 'loud';</script>'''
        source = 'https://example.org/page'
        with patch('importer.fetch_resource', side_effect=[
                (b'export const value = 1;', 'https://example.org/assets/main.js', 'utf-8'),
                (b'#!/usr/bin/env node\nexport const value = 2;', 'https://example.org/assets/lib/a.js', 'utf-8')]) as fetch:
            plan = collect_scripts(html, source)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         ['https://example.org/assets/main.js', 'https://example.org/assets/lib/a.js'])
        self.assertIn(b'import.meta.url = "https://example.org/page";', plan.modules['/modules/0.js'])
        self.assertTrue(plan.modules['/modules/2.js'].startswith(b'#!/usr/bin/env node\n\nimport.meta.url'))
        self.assertEqual(plan.unavailable, 2)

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
