from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import user_templates

class UserTemplateTests(TestCase):
    def test_snapshot_persists_and_new_site_has_independent_identity(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            store = server.store
            original = store.get(store.list()[0]['id'])
            original['base'] = 'https://example.org/'
            template = user_templates.save(db, original, 'Example')
        with make_server(directory) as server, server.store.connect() as db:
            self.assertEqual(user_templates.listing(db), [template])
            snapshot = user_templates.read(db, template['id'], 'Another Site')
        created = server.store.create(snapshot)
        self.assertEqual(created['blocks'], original['blocks'])
        self.assertNotEqual(created['id'], original['id'])
        self.assertEqual(created['name'], 'Another Site')
        self.assertEqual(created['base'], '')
