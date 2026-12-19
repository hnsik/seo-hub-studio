from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
import bulk_updates
import components
from presets import block, project


class BulkUpdatesTests(TestCase):
    def test_safe_repairs_fill_missing_fields_and_rewrite_only_local_targets(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            draft = project('Guide', '', '#123456', '#ffffff', [
                block('hero', body='A practical guide to reviewing settings.'),
                block('links', body=('Home|https://example.org/\r\nUnknown|https://example.org/missing.html\n'
                                     'Other|https://other.example/guide')),
            ])
            draft.update(title='', base='https://example.org/')
            saved = app.store.create(draft)
            options = dict(projects=[dict(id=saved['id'], revision=saved['revision'])],
                           mode='technical', rules=['metadata', 'links'])
            planned, = bulk_updates.preview(app.store, options)
            self.assertEqual(planned['count'], 4)
            self.assertEqual(app.store.get(saved['id']), saved)
            self.assertEqual(len(bulk_updates.apply(app.store, options)), 1)
            updated = app.store.get(saved['id'])
            self.assertEqual(updated['title'], 'Guide')
            self.assertEqual(updated['description'], 'A practical guide to reviewing settings.')
            self.assertEqual(updated['blocks'][0]['title'], 'Guide')
            self.assertEqual(updated['blocks'][1]['body'],
                'Home|index.html\r\nUnknown|https://example.org/missing.html\nOther|https://other.example/guide')

    def test_component_replacement_preserves_block_id_and_local_layout(self):
        root = self.enterContext(TemporaryDirectory())
        with make_server(root) as app:
            source = block('text', 'Reviewed', 'Revised copy')
            original = block('text', 'Original', 'Old copy')
            original['layout'] = {'mobile': {'text_size': 20}}
            untouched = block('text', 'Other', 'Keep this')
            saved = app.store.create(project('Guide', '', '#123456', '#ffffff', [source, original, untouched]))
            with app.store.connect() as db:
                component = components.save(db, saved, {'name': 'Reuse', 'block': source['id']})
            options = dict(projects=[dict(id=saved['id'], revision=saved['revision'])],
                           mode='component', component=component['id'],
                           blocks=[dict(project=saved['id'], block=original['id'])])
            self.assertEqual(bulk_updates.compatible_blocks(app.store, dict(options, query='orig'))['total'], 1)
            with self.assertRaisesRegex(ValueError, 'принадлежать'):
                bulk_updates.apply(app.store, dict(options, blocks=[dict(project='another', block=original['id'])]))
            bulk_updates.apply(app.store, options)
            updated = app.store.get(saved['id'])
            self.assertEqual(updated['blocks'][1]['id'], original['id'])
            self.assertEqual(updated['blocks'][1]['layout'], original['layout'])
            self.assertEqual(updated['blocks'][1]['body'], source['body'])
            self.assertEqual(updated['blocks'][2], saved['blocks'][2])
