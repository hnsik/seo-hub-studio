from tempfile import TemporaryDirectory
from unittest import TestCase

from link_manager import listing, update, update_many
from presets import block
from storage import Store, Conflict

class LinkManagerTests(TestCase):
    def test_edit_list_preserves_other_links_and_rejects_stale_revision(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        project = store.get(store.list()[0]['id'])
        links = block('links', 'References', 'First|https://example.org/a\r\nSecond|https://example.org/b')
        project['blocks'].append(links)
        project = store.save(project['id'], project, project['revision'])
        row, = listing(project, 'example.org/b')['items']
        params = dict(id=project['id'], revision=project['revision'], block=row['block'],
                      line=row['line'], previous=row['url'], url='https://example.org/updated')
        with self.assertRaises(ValueError):
            update(store, dict(params, url='javascript:void(0)'))
        changed = update(store, params)
        self.assertEqual(changed['blocks'][-1]['body'],
                         'First|https://example.org/a\r\nSecond|https://example.org/updated')
        with self.assertRaises(Conflict):
            update(store, params)

    def test_untitled_text_anchor_can_be_selected_and_retargeted_on_duplication(self):
        from pages import change_page
        from presets import project
        from render import render

        store = Store(self.enterContext(TemporaryDirectory()))
        text = block('text', body='Imported paragraph')
        link = block('navigation', body='Read|https://example.org/old')
        site = store.create(project('Site', 'Description', '#000000', '#ffffff', [text, link]))
        anchor = '#block-' + text['id']
        updated = update(store, dict(id=site['id'], revision=site['revision'], block=link['id'], line=0,
                                    previous='https://example.org/old', url=anchor))
        self.assertEqual(updated['blocks'][1]['body'], 'Read|' + anchor)
        duplicated = change_page(store, dict(id=site['id'], revision=updated['revision'],
                                             action='duplicate', slug='copy', name='Copy'))
        target = 'block-' + duplicated['pages'][0]['blocks'][0]['id']
        html, _ = render(duplicated, store.assets, slug='copy')
        self.assertIn(f'id="{target}">Imported paragraph</p>', html)
        self.assertIn(f'href="#{target}">Read</a>', html)


    def test_bulk_changes_are_atomic_and_limited_to_selected_rows(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        site = store.get(store.list()[0]['id'])
        links = block('links', 'Sources', 'First|https://example.org/a\r\nSecond|https://example.org/b\nThird|https://example.org/c')
        site['blocks'].append(links)
        site = store.save(site['id'], site, site['revision'])
        selected = [dict(slug='', block=links['id'], line=index, previous=f'https://example.org/{suffix}')
                    for index, suffix in ((0, 'a'), (2, 'c'))]
        params = dict(id=site['id'], revision=site['revision'], url='https://example.net/', selected=selected)
        with self.assertRaises(Conflict):
            update_many(store, dict(params, selected=[selected[0], dict(selected[1], previous='stale')]))
        self.assertEqual(store.get(site['id']), site)
        after = update_many(store, params)
        self.assertEqual(after['revision'], site['revision'] + 1)
        self.assertEqual(after['blocks'][-1]['body'],
                         'First|https://example.net/\r\nSecond|https://example.org/b\nThird|https://example.net/')
