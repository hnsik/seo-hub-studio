from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from backup import make_backup, restore_backup
from link_checks import create_tables, run
from presets import block, project
from render import WEB, site_files
from resource_integrity import ResourceCheck, restore_original, verify_format
from storage import Conflict, Store
from svg_media import canonical_svg


class ResourceIntegrityTests(TestCase):
    def setUp(self):
        self.store = Store(self.enterContext(TemporaryDirectory()))
        with self.store.connect() as db:
            create_tables(db)
        self.data = (WEB / 'assets/avia.webp').read_bytes()
        self.name = sha256(self.data).hexdigest() + '.webp'
        self.path = self.store.assets / self.name
        self.page = self.store.create(project('Demo', '', '#223344', '#ffeeaa', [
            block('hero', 'Title', image=self.name), block('image', image=self.name)]))

    def restore(self, **override):
        args = dict(ident=self.page['id'], revision=1, name=self.name, confirmed=True, payload=self.data)
        return restore_original(self.store, **{**args, **override})

    def check(self, *pages):
        return run(self.store, {'projects': [dict(id=p['id'], revision=p['revision']) for p in pages]})['projects']

    def test_missing_then_shared_corruption_then_backup_and_export(self):
        second = self.store.create(self.page)
        report, = self.check(self.page)
        self.assertEqual(report['findings'][0]['problem'], 'missing')
        self.assertTrue(report['findings'][0]['repairable'])
        self.assertEqual(self.restore(), {'restored': True, 'preserved': ''})
        self.path.write_bytes(b'broken')
        for report in self.check(self.page, second):
            self.assertEqual(report['counts']['broken'], 1)
            self.assertEqual(report['findings'][0]['problem'], 'checksum')
        result = self.restore()
        self.assertEqual((self.store.root / result['preserved']).read_bytes(), b'broken')
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertFalse(self.restore()['restored'])
        with patch('resource_integrity.verify_format', wraps=verify_format) as verify:
            for report in self.check(self.page, second):
                self.assertEqual(report['finding_count'], 0)
            verify.assert_called_once_with(self.name, self.data)
        self.assertEqual(self.page, self.store.get(self.page['id']))
        other = Store(self.enterContext(TemporaryDirectory()))
        restored = restore_backup(make_backup(self.page, self.store.assets), other)
        self.assertEqual(site_files(restored, other.assets)['assets/' + self.name].read_bytes(), self.data)

    def test_wrong_bytes_unconfirmed_and_stale_version_cannot_replace(self):
        self.path.write_bytes(b'broken')
        for values in (dict(payload=b'wrong'), dict(confirmed=False), dict(confirmed=1),
                       dict(name='../' + self.name), dict(name='avia.webp'), dict(revision=True)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.restore(**values)
        p = self.store.create(project('Elsewhere', '', '#123456', '#654321', [block('hero', 'Title')]))
        with self.assertRaisesRegex(ValueError, 'нет такого'):
            self.restore(ident=p['id'])
        self.store.save(self.page['id'], dict(self.page, name='Updated'), 1)
        with self.assertRaises(Conflict):
            self.restore()
        self.assertEqual(self.path.read_bytes(), b'broken')
        self.assertFalse((self.store.root / 'damaged-assets').exists())

    def test_target_symlink_is_not_followed_or_replaced(self):
        external = self.store.root / 'other.bin'
        external.write_bytes(b'keep')
        try:
            self.path.symlink_to(external)
        except OSError:
            # Some Windows runners disallow creating symbolic links.
            with patch.object(Path, 'is_symlink', return_value=True):
                with self.assertRaises(ValueError):
                    self.restore()
            return
        self.assertEqual(ResourceCheck(self.store.assets).check(self.name)['status'], 'unknown')
        with self.assertRaises(ValueError):
            self.restore()
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(external.read_bytes(), b'keep')

    def test_replace_failure_leaves_existing_asset_untouched(self):
        self.path.write_bytes(b'previous')
        with patch('resource_integrity.os.replace', side_effect=OSError), self.assertRaises(OSError):
            self.restore()
        self.assertEqual(self.path.read_bytes(), b'previous')
        self.assertEqual(list(self.store.assets.iterdir()), [self.path])

    def test_decoding_detects_truncated_image_despite_matching_checksum(self):
        contents = self.data[:24]
        name = sha256(contents).hexdigest() + '.webp'
        (self.store.assets / name).write_bytes(contents)
        result = ResourceCheck(self.store.assets).check(name)
        self.assertEqual((result['status'], result['problem']), ('broken', 'format'))
        self.assertFalse(result.get('repairable'))

    def test_inspection_budget_does_not_turn_unknown_into_missing(self):
        self.path.write_bytes(self.data)
        limited = ResourceCheck(self.store.assets)
        limited.remaining = len(self.data) - 1
        self.assertEqual(limited.check(self.name)['status'], 'unknown')
        self.assertEqual(limited.check('1' * 64 + '.webp')['problem'], 'missing')

    def test_recover_svg_uses_the_same_canonical_form_as_import(self):
        raw = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><circle cx="8" cy="8" r="3"/></svg>'
        safe = canonical_svg(raw)
        name = sha256(safe).hexdigest() + '.svg'
        p = self.store.create(project('Logo', '', '#102030', '#cbcbcb', [block('hero', 'Demo', image=name)]))
        self.restore(ident=p['id'], name=name, payload=raw)
        self.assertEqual((self.store.assets / name).read_bytes(), safe)
        report, = self.check(p)
        self.assertEqual(report['finding_count'], 0)
