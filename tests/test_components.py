from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import components

class ComponentsTests(TestCase):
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
