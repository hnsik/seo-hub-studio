from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from backup import make_backup, restore_backup, write_asset
from render import export
from storage import Store, clean

class SocialTests(TestCase):
    def test_exported_card_icon_and_backup(self):
        temp = self.enterContext(TemporaryDirectory())
        store = Store(temp)
        project = store.get(store.list()[0]['id'])
        icon = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')
        name = sha256(icon).hexdigest() + '.png'
        write_asset(store.assets, name, icon)
        project = clean(dict(project, base='https://example.org/', social_image=name, favicon=name,
                             social_title='Review "test"', social_alt='Alternative'))
        with ZipFile(BytesIO(export(project, store.assets))) as zip_file:
            doc = zip_file.read('index.html').decode()
            self.assertIn('content="Review &quot;test&quot;"', doc)
            self.assertIn('content="https://example.org/assets/' + name + '"', doc)
            self.assertIn('rel="icon" type="image/png" href="assets/' + name + '"', doc)
            self.assertEqual(zip_file.read('assets/' + name), icon)
        restored = restore_backup(make_backup(project, store.assets), store)
        self.assertEqual(restored['favicon'], name)
        self.assertEqual(restored['social_image'], name)

    def test_validation_rejects_non_image_card_and_icon(self):
        store = Store(self.enterContext(TemporaryDirectory()))
        project = store.get(store.list()[0]['id'])
        with self.assertRaises(ValueError):
            clean(dict(project, social_image='a' * 64 + '.mp4'))
        with self.assertRaises(ValueError):
            clean(dict(project, favicon='crash.webp'))
