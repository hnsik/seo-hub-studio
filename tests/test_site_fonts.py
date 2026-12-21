from hashlib import sha256
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

from backup import make_backup, restore_backup
import google_fonts
from presets import block, project
from render import site_files
from site_fonts import clean_fonts, compress_woff2, inspect_font
from storage import Store


def example_font(extension='ttf', family='Studio Test'):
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
    builder.setupNameTable({'familyName': family, 'styleName': 'Regular', 'fullName': family,
                            'psName': 'StudioTest-Regular'})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    builder.setupPost()
    if extension in ('woff', 'woff2'):
        builder.font.flavor = extension
    data = BytesIO()
    builder.save(data)
    return data.getvalue()


class SiteFontTests(TestCase):
    def test_woff2_repackages_ttf_and_otf_with_identical_unicode_mapping(self):
        for extension in ('ttf', 'otf'):
            with self.subTest(extension=extension):
                raw = example_font(extension)
                optimized = compress_woff2(raw)
                self.assertLess(len(optimized), len(raw))
                with TTFont(BytesIO(raw)) as original, TTFont(BytesIO(optimized)) as copy:
                    self.assertEqual(copy.getBestCmap(), original.getBestCmap())
                    self.assertEqual(copy['name'].getBestFamilyName(), original['name'].getBestFamilyName())
                    self.assertEqual(copy['hmtx'].metrics, original['hmtx'].metrics)
        with self.assertRaises(ValueError):
            compress_woff2(example_font('woff2'))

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
            self.assertNotIn('FONT-LICENSES.txt', files)


GOOGLE_TEST_LICENSE = b'Original fixture copyright\n\nTest license terms.\n'


def mock_google_resource(url, types, limit, *, same_origin):
    if url.endswith('/OFL.txt'):
        return GOOGLE_TEST_LICENSE, url, 'utf-8'
    return example_font(family='PT Sans'), url, 'utf-8'


class GoogleFontTests(TestCase):
    def test_catalog_download_preserves_license_and_offline_assets(self):
        with patch.dict(google_fonts.FAMILIES, ptsans=('PT Sans', sha256(GOOGLE_TEST_LICENSE).hexdigest())), \
                patch('google_fonts.fetch_resource', side_effect=mock_google_resource) as fetch:
            raw, imported = google_fonts.download('ptsans', 700, 'italic')
        license_call, font_call = fetch.call_args_list
        base = f'{google_fonts.REPOSITORY}/{google_fonts.REVISION}/ofl/ptsans/'
        self.assertEqual(license_call.args[0], base + 'OFL.txt')
        self.assertEqual(font_call.args[0], base + 'PT_Sans-Web-BoldItalic.ttf')
        self.assertTrue(all(call.kwargs['same_origin'] for call in fetch.call_args_list))
        self.assertEqual(imported['license_text'].encode(), GOOGLE_TEST_LICENSE)
        self.assertEqual(imported['file'], sha256(raw).hexdigest() + '.ttf')
        face = {key: imported[key] for key in ('file', 'family', 'license', 'license_text', 'source', 'weight', 'style')}
        face['approved'] = True
        settings = {'fallback': 'system', 'faces': [face, dict(face, weight=400)]}
        with TemporaryDirectory() as source, TemporaryDirectory() as target:
            store = Store(source)
            (store.assets / face['file']).write_bytes(raw)
            site = project('Google Fonts', '', '#123456', '#abcdef', [block('hero', 'A Б')])
            saved = store.create(dict(site, custom_fonts=settings))
            target_store = Store(target)
            restored = restore_backup(make_backup(saved, store.assets), target_store)
            self.assertEqual(restored['custom_fonts'], settings)
            files = site_files(restored, target_store.assets)
            self.assertEqual(files['assets/' + face['file']].read_bytes(), raw)
            self.assertEqual(files['FONT-LICENSES.txt'].count(GOOGLE_TEST_LICENSE), 1)
            self.assertIn(face['source'].encode(), files['FONT-LICENSES.txt'])
            self.assertNotIn(b'google', files['index.html'].lower().split(b'@font-face')[1].split(b'</style>')[0])

    def test_rejects_unknown_choices_and_unverified_license(self):
        with patch('google_fonts.fetch_resource', side_effect=mock_google_resource) as fetch:
            for values in [('https://example.org', 400, 'normal'), ('ptsans', 300, 'normal'),
                           ('ptsans', 700, []), ('ptsans', 400.0, 'normal')]:
                with self.subTest(values=values), self.assertRaises(ValueError):
                    google_fonts.download(*values)
            fetch.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'подтвердить текст лицензии'):
                google_fonts.download('ptsans', 400, 'normal')
            self.assertEqual(fetch.call_count, 1)
