from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from auto_responsive import apply, plan, proposed_project
from presets import block, project
from render import site_files
from storage import Conflict, Store


class AutoResponsiveTests(TestCase):
    def test_proposals_are_page_scoped_and_do_not_change_other_profiles(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            container = uuid4().hex
            cards = block('features', 'Cards', 'One|First\nTwo|Second')
            nav = block('navigation', 'Links', 'One|https://example.org/one\nTwo|https://example.org/two')
            table = block('data_table', 'Comparison', 'Plan|Price\nBasic|15')
            cards['containers'] = nav['containers'] = [container]
            cards['layout'] = {'mobile': {'columns': 2, 'text_size': 14, 'height': 130},
                               'tablet': {'columns': 3}}
            featured = dict(block('hero', 'Preview'), image='avia.webp')
            site = project('Adapted import', '', '#112233', '#654880', [featured, cards, nav, table])
            site['container_layout'] = {container: {'desktop': dict(mode='grid', columns=2, gap=18, align='start')}}
            original = store.create(site)
            options = dict(id=original['id'], revision=original['revision'], page='')
            groups = plan(store, options)['groups']
            self.assertEqual({group['id'] for group in groups},
                             {'containers', 'cards', 'navigation', 'tables', 'media', 'text', 'dimensions'})
            chosen = dict(options, groups=['containers', 'cards', 'tables', 'media', 'text', 'dimensions'])
            draft, slug, count = proposed_project(store, chosen)
            self.assertGreater(count, 0)
            self.assertEqual(slug, '')
            self.assertEqual(store.get(original['id']), original)
            saved = apply(store, chosen)
            self.assertEqual(saved['revision'], original['revision'] + 1)
            self.assertEqual(saved['blocks'][1]['layout'], {'mobile': {'columns': 1, 'text_size': 16},
                                                            'tablet': {'columns': 3}})
            self.assertEqual(saved['container_layout'][container]['desktop']['columns'], 2)
            self.assertEqual(saved['container_layout'][container]['mobile']['columns'], 1)
            self.assertNotIn('layout', saved['blocks'][2])
            self.assertEqual(saved['blocks'][3]['layout']['mobile']['table_phone'], 'fit')
            self.assertTrue(saved['blocks'][0]['layout']['mobile']['fit_media'])
            self.assertIn(b'table-layout:fixed', site_files(saved, store.assets)['index.html'])
            self.assertEqual(draft['blocks'], saved['blocks'])
            self.assertEqual([row['id'] for row in plan(store, dict(options, revision=saved['revision']))['groups']],
                             ['navigation'])
            with self.assertRaises(Conflict):
                apply(store, chosen)

    def test_wide_tables_keep_their_columns_and_empty_selection_is_rejected(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            table = block('data_table', 'Wide', 'One|Two|Three|Four\nA|B|C|D')
            saved = store.create(project('Table', '', '#112233', '#654880', [table]))
            data = dict(id=saved['id'], revision=saved['revision'], page='')
            with self.assertRaises(ValueError):
                apply(store, dict(data, groups=[]))
            with self.assertRaises(ValueError):
                apply(store, dict(data, groups=['unknown']))
            changed = apply(store, dict(data, groups=['tables']))
            self.assertEqual(changed['blocks'][0]['layout']['mobile']['table_phone'], 'scroll')
            self.assertEqual(changed['blocks'][0]['body'], saved['blocks'][0]['body'])

    def test_imported_table_preserves_structure_and_escapes_text_in_site(self):
        from block_markup import semantic_table
        with TemporaryDirectory() as directory:
            store = Store(directory)
            table = block('custom_html', 'Rates', '<table><tr><th scope="row" rowspan="2">Group</th>'
                          '<td>&lt;img&gt;</td></tr><tr><td colspan="2">Cost</td></tr></table>')
            saved = store.create(project('Table', '', '#112233', '#654880', [table]))
            data = dict(id=saved['id'], revision=saved['revision'], page='', groups=['tables'])
            changed = apply(store, data)
            markup = site_files(changed, store.assets)['index.html']
            self.assertIn(b'<th rowspan="2" scope="row">Group</th>', markup)
            self.assertIn(b'<td colspan="2">Cost</td>', markup)
            self.assertIn(b'<td>&lt;img&gt;</td>', markup)
            self.assertIn(b'overscroll-behavior-inline:contain', markup)
            self.assertNotIn(b'<iframe', markup)
            self.assertIsNone(semantic_table(dict(table, code={'css': 'td{color:red}'})))
            for text in ['<td onclick="bad()">X</td>', '<td><img/></td>', '<script/>', '<td>&invalid;</td>']:
                self.assertIsNone(semantic_table(dict(table, body='<table><tr>' + text + '</tr></table>')))
