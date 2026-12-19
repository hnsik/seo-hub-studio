from hashlib import sha256
from tempfile import TemporaryDirectory
from unittest import TestCase

from backup import make_backup, read_backup, restore_backup
from presets import block, project
from render import site_files
from storage import Store
from svg_media import LIMIT, canonical_svg

DRAWING = b'''<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 16" width="20" height="16">
  <title>Two colours</title>
  <defs><linearGradient id="colour"><stop offset="0" stop-color="#fe0000"/>
    <stop offset="1" stop-color="#0044ee"/></linearGradient></defs>
  <rect width="20" height="16" fill="url(#colour)" />
</svg>'''


class SvgMediaTests(TestCase):
    def test_static_svg_is_preserved_and_canonical(self):
        result = canonical_svg(DRAWING)
        self.assertEqual(result, canonical_svg(result))
        self.assertIn(b'<title>Two colours</title>', result)
        self.assertIn(b'fill="url(#colour)"', result)
        self.assertEqual(canonical_svg(b'<svg viewBox="0 0 4 4"/>'),
                         canonical_svg(b'<s:svg xmlns:s="http://www.w3.org/2000/svg" viewBox="0 0 4 4"/>'))

    def test_rejects_active_or_external_content_and_skips_processing_instructions(self):
        for html in [b'<script>alert(1)</script>', b'<rect onload="alert(1)"/>',
                     b'<rect style="fill:red"/>', b'<foreignObject><iframe/></foreignObject>',
                     b'<image href="https://example.org/image.png"/>', b'<use href="#other"/>',
                     b'<path fill="url(https://example.org/source.svg#paint)"/>',
                     b'<path fill="url(&#x68;ttps://example.org/source.svg#paint)"/>',
                     b'<path fill="url(#missing)"/>', b'<rect xml:base="https://example.org/"/>',
                     b'<rect id="duplicate"/><rect id="duplicate"/>', b'<svg><rect/></svg>',
                     b'<g xmlns="https://example.org/"><path/></g>']:
            with self.subTest(html=html), self.assertRaises(ValueError):
                canonical_svg(b'<svg xmlns="http://www.w3.org/2000/svg">' + html + b'</svg>')
        with self.assertRaises(ValueError):
            canonical_svg(b'<!DOCTYPE svg [<!ENTITY text SYSTEM "file:///a">]><svg><title>&text;</title></svg>')
        self.assertEqual(canonical_svg(b'<?xml-stylesheet href="https://example.org/style.css"?><svg/>'),
                         canonical_svg(b'<svg/>'))

    def test_limits_document_size_depth_and_elements(self):
        for svg in [b' ' * LIMIT + b'<svg/>', b'<svg>' + b'<g>' * 25 + b'</g>' * 25 + b'</svg>',
                    b'<svg>' + b'<path/>' * 2048 + b'</svg>']:
            with self.subTest(size=len(svg)), self.assertRaises(ValueError):
                canonical_svg(svg)

    def test_backup_rejects_an_active_or_noncanonical_svg_with_a_valid_hash(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            for payload in (b'<svg><script>x</script></svg>', DRAWING):
                with self.subTest(payload=payload):
                    name = sha256(payload).hexdigest() + '.svg'
                    (store.assets / name).write_bytes(payload)
                    picture = dict(block('image', 'Example drawing'), image=name)
                    site = store.create(project('Drawing', '', '#123456', '#ffffff', [picture]))
                    with self.assertRaises(ValueError):
                        read_backup(make_backup(site, store.assets))

    def test_backup_restores_the_asset_in_a_new_workspace(self):
        with TemporaryDirectory() as source, TemporaryDirectory() as destination:
            store = Store(source)
            target = Store(destination)
            svg = canonical_svg(DRAWING)
            name = sha256(svg).hexdigest() + '.svg'
            (store.assets / name).write_bytes(svg)
            picture = dict(block('image', 'Example drawing'), image=name)
            site = store.create(project('Drawing', '', '#123456', '#ffffff', [picture]))
            restored = restore_backup(make_backup(site, store.assets), target)
            files = site_files(restored, target.assets)
            self.assertEqual(files['assets/' + name].read_bytes(), svg)
            self.assertIn(f'src="assets/{name}"'.encode(), files['index.html'])
