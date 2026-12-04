from io import BytesIO
from unittest import TestCase

from PIL import Image

from backup import media_type
from image_processing import ANCHORS, RATIOS, convert, settings


def raster_fixture(color=(0, 0, 255, 140)):
    with Image.new('RGBA', (96, 64), 'red') as image:
        image.paste(color, (32, 0, 96, 64))
        buffer = BytesIO()
        image.save(buffer, 'PNG')
        return buffer.getvalue()


class ImageProcessingTests(TestCase):
    def test_crop_resize_and_formats(self):
        for extension in ('png', 'jpg', 'webp', 'avif'):
            with self.subTest(extension=extension):
                payload, size = convert(raster_fixture(), extension, RATIOS['square'], ANCHORS['right'], 40, 90)
                self.assertEqual(size, (40, 40))
                self.assertEqual(media_type(payload), extension)
                with Image.open(BytesIO(payload)) as output:
                    red, green, blue, alpha = output.convert('RGBA').getpixel((20, 20))
                    self.assertGreater(blue, 225)
                    self.assertLess(red, 145)
                    self.assertAlmostEqual(alpha, 255 if extension == 'jpg' else 140, delta=2)

    def test_exif_orientation_no_upscaling_or_animation(self):
        with Image.new('RGB', (64, 40), 'red') as image:
            metadata = Image.Exif()
            metadata[274] = 6
            buffer = BytesIO()
            image.save(buffer, 'JPEG', exif=metadata)
        payload, size = convert(buffer.getvalue(), 'png', None, ANCHORS['center'], 200, 80)
        with Image.open(BytesIO(payload)) as image:
            self.assertEqual(size, (40, 64))
            self.assertNotIn(274, image.getexif())
        with Image.new('RGB', (64, 40), 'red') as first, Image.new('RGB', (64, 40), 'blue') as second:
            buffer = BytesIO()
            first.save(buffer, 'WEBP', save_all=True, append_images=[second], duration=100)
        with self.assertRaisesRegex(ValueError, 'статическое'):
            convert(buffer.getvalue(), 'jpg', None, ANCHORS['center'], 40, 80)

    def test_invalid_batch_and_options_are_rejected(self):
        valid = dict(files=['avia.webp'], format='avif', ratio='original', anchor='center', long_edge=80, quality=85)
        for extra in (dict(files=['../avia.webp']), dict(files=['avia.webp'] * 2), dict(files=[[]]),
                      dict(format=[]), dict(long_edge=6000), dict(long_edge=True), dict(quality=0)):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                settings(dict(valid, **extra))
