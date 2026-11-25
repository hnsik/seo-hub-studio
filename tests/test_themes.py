from tempfile import TemporaryDirectory
from unittest import TestCase

from app import make_server
from themes import list_palettes, save_palette

class ThemeTests(TestCase):
    def test_palette_persists_after_reopen(self):
        directory = self.enterContext(TemporaryDirectory())
        with make_server(directory) as server, server.store.connect() as db:
            palette = save_palette(db, {'name': ' Studio ', 'background': '#AA00BB', 'accent': '#ffffff'})
            with self.assertRaises(ValueError):
                save_palette(db, dict(palette, accent='red; color: blue'))
        with make_server(directory) as server, server.store.connect() as db:
            rows = list_palettes(db)
        self.assertGreater(len(rows), 1)
        self.assertIn(dict(palette, name='Studio', background='#aa00bb'), rows)
