from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen

from backup import make_backup, restore_backup
from presets import block, project
from render import site_files
from site_fonts import clean_fonts, inspect_font
from storage import Store


def example_font(extension='ttf'):
    """Generate a tiny original font with Latin A and Cyrillic Б."""
    cff = extension == 'otf'
    builder = FontBuilder(1000, isTTF=not cff)
    glyph_order = ['.notdef', 'latinA', 'cyrillicB']
    builder.setupGlyphOrder(glyph_order)
    builder.setupCharacterMap({65: 'latinA', 1041: 'cyrillicB'})
    glyphs = {}
    for name in glyph_order:
        pen = T2CharStringPen(600, None) if cff else TTGlyphPen(None)
        if name != '.notdef':
            pen.moveTo((20, 0))
            pen.lineTo((280, 670))
            pen.lineTo((540, 0))
            pen.closePath()
        glyphs[name] = pen.getCharString() if cff else pen.glyph()
    if cff:
        builder.setupCFF('StudioTest-Regular', {'FullName': 'Studio Test', 'FamilyName': 'Studio Test'}, glyphs, {})
    else:
        builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 20 if name != '.notdef' else 0) for name in glyph_order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({'familyName': 'Studio Test', 'styleName': 'Regular', 'fullName': 'Studio Test',
                            'psName': 'StudioTest-Regular'})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    if extension in ('woff', 'woff2'):
        builder.font.flavor = extension
    data = BytesIO()
    builder.save(data)
    return data.getvalue()


class SiteFontTests(TestCase):
    def test_font_formats_and_real_unicode_coverage(self):
        for extension in ('ttf', 'otf', 'woff', 'woff2'):
            with self.subTest(extension=extension):
                info = inspect_font(example_font(extension), 'A Б В A')
                self.assertEqual(info['extension'], extension)
                self.assertEqual(info['family'], 'Studio Test')
                self.assertEqual(info['checked'], 3)
                self.assertEqual(info['missing'], ['В'])
        with self.assertRaises(ValueError):
            inspect_font(b'\x00\x01\x00\x00' + bytes(48))
        compressed = bytearray(example_font('woff2'))
        compressed[16:20] = (32 * 1024 * 1024).to_bytes(4, 'big')
        with self.assertRaises(ValueError):
            inspect_font(bytes(compressed))

    def test_licensed_fonts_survive_backup_and_offline_export(self):
        sample = example_font('woff2')
        filename = sha256(sample).hexdigest() + '.woff2'
        face = dict(file=filename, family='Studio Test', license='Original test fixture',
                    approved=True, weight=400, style='normal')
        settings = dict(fallback='serif', faces=[face])
        with self.assertRaises(ValueError):
            clean_fonts(dict(fallback='serif', faces=[dict(face, approved=False)]))
        with self.assertRaises(ValueError):
            clean_fonts(dict(fallback='serif', faces=[face, face]))
        with TemporaryDirectory() as source, TemporaryDirectory() as target:
            store = Store(source)
            (store.assets / filename).write_bytes(sample)
            site = project('Local Fonts', '', '#123456', '#abcdef', [block('hero', 'A Б')])
            saved = store.create(dict(site, custom_fonts=settings))
            target_store = Store(target)
            restored = restore_backup(make_backup(saved, store.assets), target_store)
            self.assertEqual(restored['custom_fonts'], settings)
            files = site_files(restored, target_store.assets)
            self.assertEqual(files[f'assets/{filename}'].read_bytes(), sample)
            self.assertIn(b'@font-face{font-family:"Studio Custom"', files['index.html'])
            self.assertIn(b'font-display:swap', files['index.html'])
            self.assertIn(b'--site-font:"Studio Custom",Georgia,serif', files['index.html'])
