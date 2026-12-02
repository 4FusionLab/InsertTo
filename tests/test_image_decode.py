"""Image picker inputs and pre-decode size checks on all supported platforms."""

from pathlib import Path
import shutil
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from InsertTo import image_decode


class DecoderInputTests(unittest.TestCase):
    def test_unicode_filename_and_uppercase_extension(self):
        fixture = Path(__file__).with_name('fixtures') / 'transparent-logo.png'
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'Белый логотип #1.PNG'
            shutil.copyfile(fixture, path)
            self.assertEqual(image_decode.load_image(path), image_decode.load_image(fixture))

    def test_truncated_and_mislabeled_files(self):
        with TemporaryDirectory() as directory:
            for name, data in [('broken.jpg', b'\xff\xd8\xff\xc0\x00'),
                               ('wrong.png', b'not a png'),
                               ('renamed.gif', b'GIF89a')]:
                with self.subTest(name=name):
                    path = Path(directory) / name
                    path.write_bytes(data)
                    with self.assertRaises(ValueError):
                        image_decode.load_image(path)

    def test_rejects_empty_or_oversized_canvas_before_native_decode(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'header.png'
            for size in [(0, 40), (8192, 8192)]:
                with self.subTest(size=size):
                    path.write_bytes(bytes.fromhex('89504e470d0a1a0a0000000d49484452') +
                                     struct.pack('>II', *size))
                    with patch.object(image_decode, '_mac_rgba') as decode:
                        with self.assertRaisesRegex(ValueError, '16 megapixels'):
                            image_decode.load_image(path)
                        decode.assert_not_called()
