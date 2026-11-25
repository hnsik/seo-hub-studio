from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import components

class ComponentsTests(TestCase):
    def test_nested_project_backup_preserves_structure_anchor_and_standalone_component(self):
        from backup import make_backup, restore_backup
        from pages import change_page
        from presets import block, project
        from site_audit import check_site

        data = self.enterContext(TemporaryDirectory())
        with make_server(data) as server:
            store = server.store
            article = block('text', 'Article', 'Nested anchor')
            article['containers'] = ['a' * 32, 'b' * 32]
            second = block('text', 'Other section')
            second['containers'] = ['a' * 32]
            nav = block('button', 'Jump', button='Go to article', url='#block-' + article['id'])
            layout = {'a' * 32: {'desktop': {'mode': 'grid', 'gap': 16, 'align': 'stretch', 'columns': 2}}}
            theme = {'font': 'serif', 'text_color': '#abcdef'}
            site = store.create(dict(project('Containers', 'Description', '#112233', '#6644aa',
                                             [nav, article, second]), container_layout=layout, theme_style=theme))
            restored = restore_backup(make_backup(site, store.assets), store)
            self.assertEqual(restored['blocks'], site['blocks'])
            self.assertEqual(restored['container_layout'], layout)
            self.assertEqual(restored['theme_style'], theme)
            duplicate = change_page(store, {'id': site['id'], 'revision': site['revision'], 'action': 'duplicate',
                                            'name': 'Copy', 'slug': 'copy', 'from': ''})
            self.assertEqual(duplicate['pages'][0]['container_layout'], layout)
            self.assertEqual(duplicate['pages'][0]['blocks'][1]['containers'], article['containers'])
            self.assertEqual([item for item in check_site(restored, store.assets)['findings'] if item['level'] == 'error'], [])
            with store.connect() as db:
                saved = components.save(db, restored, {'block': article['id'], 'name': 'Article'})
                instance = components.instantiate(db, saved['id'])
            self.assertNotIn('containers', instance)
            self.assertEqual(instance['body'], article['body'])

    def test_component_survives_restart_and_inserts_as_an_independent_block(self):
        data = self.enterContext(TemporaryDirectory())
        with make_server(data) as server:
            store = server.store
            site = store.get(store.list()[0]['id'])
            original = site['blocks'][0]
            with store.connect() as db:
                owned = components.save(db, site, {'block': original['id'], 'name': 'Header'})
        with make_server(data) as server, server.store.connect() as db:
            self.assertEqual(components.listing(db), [owned])
            first = components.instantiate(db, owned['id'])
            second = components.instantiate(db, owned['id'])
        self.assertNotEqual(first['id'], original['id'])
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(first['title'], original['title'])

    def test_additional_components_render_semantic_markup(self):
        from presets import block
        from render import render
        from storage import clean

        data = self.enterContext(TemporaryDirectory())
        with make_server(data) as server:
            site = server.store.get(server.store.list()[0]['id'])
            site['blocks'].extend([
                block('quote', 'Author', '<script>'),
                block('glossary', 'Terms', 'Term|Value'),
                block('checklist', 'Checks', 'First\nSecond'),
                block('timeline', 'History', '2026|Event'),
                block('comparison', 'Comparison', 'Price|1|2'),
                block('contact', 'Contacts', 'Address'),
            ])
            markup, _ = render(clean(site), server.store.assets)
        for expected in ('<blockquote><p>&lt;script&gt;', '<dt>Term</dt><dd>Value</dd>',
                         '<li>First</li>', '<strong>2026</strong><p>Event</p>',
                         '<th scope="row">Price</th><td>1</td><td>2</td>', '<address><p>Address</p>'):
            self.assertIn(expected, markup)
