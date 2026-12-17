#!/usr/bin/env python3
"""Offline stdlib tests for tools/photo_analyzer.py."""

import os
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

TOOLS_DIR = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS_DIR))

import photo_analyzer


def _has_pillow():
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return True


def minimal_png_bytes():
    """1x1 RGB PNG with no EXIF segment."""

    def chunk(tag, data):
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', crc)

    ihdr = struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b'\x00\xff\x00\x00')
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


EXIF_TAGS = {
    36867: 'DateTimeOriginal',
    306: 'DateTime',
    271: 'Make',
    272: 'Model',
    34853: 'GPSInfo',
}
GPS_TAGS = {
    1: 'GPSLatitudeRef',
    2: 'GPSLatitude',
    3: 'GPSLongitudeRef',
    4: 'GPSLongitude',
}


class FakeImage:
    def __init__(self, exif=None, fail=None):
        self._exif = exif
        self._fail = fail

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def _getexif(self):
        if self._fail in ('_getexif', 'both'):
            raise RuntimeError('_getexif failed')
        return self._exif

    def getexif(self):
        if self._fail in ('getexif', 'both'):
            raise RuntimeError('getexif failed')
        if self._fail == '_getexif-only':
            return self._exif
        return self._exif or {}


def _fake_pillow(open_image):
    pil = types.ModuleType('PIL')
    pil.__path__ = []
    pil.__package__ = 'PIL'
    image_mod = types.ModuleType('PIL.Image')
    image_mod.open = open_image
    pil.Image = image_mod
    exif_mod = types.ModuleType('PIL.ExifTags')
    exif_mod.TAGS = dict(EXIF_TAGS)
    exif_mod.GPSTAGS = dict(GPS_TAGS)
    pil.ExifTags = exif_mod
    return patch.dict(sys.modules, {
        'PIL': pil,
        'PIL.Image': image_mod,
        'PIL.ExifTags': exif_mod,
    })


class PhotoAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def run_cli(self, photo_dir, output):
        script = TOOLS_DIR / 'photo_analyzer.py'
        proc = subprocess.run(
            [sys.executable, str(script), '--dir', str(photo_dir), '--output', str(output)],
            check=False,
            capture_output=True,
            text=True,
        )
        return proc

    def run_main(self, photo_dir, output):
        argv = ['photo_analyzer.py', '--dir', str(photo_dir), '--output', str(output)]
        with patch.object(sys, 'argv', argv):
            photo_analyzer.main()
        return Path(output).read_text(encoding='utf-8')

    def assert_no_unknown(self, report):
        self.assertNotIn('- unknown', report)
        for line in report.splitlines():
            stripped = line.strip()
            if stripped.startswith('- '):
                self.assertNotEqual(stripped, '- unknown')
                self.assertFalse(stripped.endswith(' unknown'))

    def test_png_without_exif_report_uses_filename(self):
        self.write('album/beach.png', minimal_png_bytes())
        self.write('album/notes.txt', b'not a photo')
        output = self.root / 'nested' / 'report.md'
        proc = self.run_cli(self.root / 'album', output)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = output.read_text(encoding='utf-8')
        self.assertIn('## 无时间信息的照片（1 张）', report)
        self.assertIn('- beach.png', report)
        self.assertNotIn('notes.txt', report)
        self.assert_no_unknown(report)
        self.assertIn('总照片数：1', report)
        self.assertTrue(output.is_file())

    def test_missing_pillow_preserves_filename(self):
        photo = self.write('holiday.png', minimal_png_bytes())
        with patch.dict(sys.modules, {'PIL': None, 'PIL.Image': None, 'PIL.ExifTags': None}):
            info = photo_analyzer.get_exif_data(str(photo))
            output = self.root / 'no-pillow.md'
            report = self.run_main(self.root, output)
        self.assertEqual(info['file'], 'holiday.png')
        self.assertEqual(info['path'], str(photo))
        self.assertIn('Pillow', info['error'])
        self.assertNotIn('date_taken', info)
        self.assertIn('- holiday.png', report)
        self.assertIn('Pillow 未安装', report)
        self.assert_no_unknown(report)

    def test_corrupt_image_preserves_filename(self):
        photo = self.write('broken.jpg', b'\x00\x01this is not an image')
        info = photo_analyzer.get_exif_data(str(photo))
        self.assertEqual(info['file'], 'broken.jpg')
        self.assertEqual(os.path.basename(info['path']), 'broken.jpg')
        self.assertTrue(info.get('error'))
        output = self.root / 'corrupt.md'
        report = self.run_main(self.root, output)
        self.assertIn('- broken.jpg', report)
        self.assert_no_unknown(report)

    def test_open_and_exif_reader_failures_preserve_filename(self):
        def open_broken(path):
            raise OSError(f'cannot identify image file {path}')

        with _fake_pillow(open_broken):
            info = photo_analyzer.get_exif_data('/tmp/photos/cloud.jpg')
        self.assertEqual(info['file'], 'cloud.jpg')
        self.assertIn('cannot identify', info['error'])

        def open_readers_fail(path):
            return FakeImage(fail='both')

        with _fake_pillow(open_readers_fail):
            info = photo_analyzer.get_exif_data('/tmp/photos/storm.JPEG')
        self.assertEqual(info['file'], 'storm.JPEG')
        self.assertIn('error', info)
        self.assertNotIn('date_taken', info)

    def test_no_exif_mapping_preserves_filename_without_error(self):
        def open_image(path):
            return FakeImage(exif=None)

        with _fake_pillow(open_image):
            info = photo_analyzer.get_exif_data('/data/plain.png')
        self.assertEqual(info, {'file': 'plain.png', 'path': '/data/plain.png'})

    def test_getexif_fallback_and_valid_metadata(self):
        def open_image(path):
            name = os.path.basename(path)
            if name == 'legacy.jpg':
                image = FakeImage(exif={
                    36867: b'2017:01:02 03:04:05',
                    271: 'Sony',
                    272: 'A7',
                })
                image._fail = '_getexif-only'
                def _getexif():
                    raise RuntimeError('legacy reader failed')
                image._getexif = _getexif
                return image
            if name == 'zeta.jpg':
                return FakeImage(exif={
                    36867: b'2019:03:01 08:09:10\x00',
                    271: 'Canon',
                    272: 'R5',
                    34853: {
                        1: 'S',
                        2: (22.0, 30.0, 0.0),
                        3: b'W',
                        4: ((43, 1), (15, 1), (30, 1)),
                    },
                })
            if name == 'alpha.JPG':
                return FakeImage(exif={
                    306: '2021:11:11 12:00:00',
                    271: 'Nikon',
                    272: 'Z7',
                    34853: 12345,
                })
            if name == 'bad-gps.png':
                return FakeImage(exif={
                    36867: '2022:02:03 04:05:06',
                    271: 'Fujifilm',
                    34853: {
                        1: 'N',
                        2: ((1, 0), (0, 1), (0, 1)),
                        3: 'E',
                        4: 'not-a-coordinate',
                    },
                })
            return FakeImage(exif={})

        photos = self.root / 'shots'
        for name in ('zeta.jpg', 'alpha.JPG', 'legacy.jpg', 'bad-gps.png', 'plain.png'):
            self.write(Path('shots') / name, b'unused-by-fake-reader')
        output = self.root / 'timeline.md'
        with _fake_pillow(open_image):
            zeta = photo_analyzer.get_exif_data(str(photos / 'zeta.jpg'))
            bad = photo_analyzer.get_exif_data(str(photos / 'bad-gps.png'))
            legacy = photo_analyzer.get_exif_data(str(photos / 'legacy.jpg'))
            report = self.run_main(photos, output)

        self.assertEqual(legacy['file'], 'legacy.jpg')
        self.assertEqual(legacy['date_taken'], '2017:01:02 03:04:05')
        self.assertNotIn('error', legacy)

        self.assertEqual(zeta['file'], 'zeta.jpg')
        self.assertEqual(zeta['date_taken'], '2019:03:01 08:09:10')
        self.assertAlmostEqual(zeta['gps']['lat'], -22.5)
        self.assertAlmostEqual(zeta['gps']['lon'], -(43 + 15 / 60 + 30 / 3600))

        self.assertEqual(bad['file'], 'bad-gps.png')
        self.assertEqual(bad['date_taken'], '2022:02:03 04:05:06')
        self.assertNotIn('gps', bad)

        self.assertIn('总照片数：5', report)
        self.assertIn('有时间信息：4', report)
        self.assertIn('有位置信息：1', report)
        self.assertIn('- **2017:01:02** — legacy.jpg', report)
        self.assertIn('- **2019:03:01** — zeta.jpg (GPS: -22.5000, -43.2583)', report)
        self.assertIn('- **2021:11:11** — alpha.JPG', report)
        self.assertIn('- **2022:02:03** — bad-gps.png', report)
        self.assertLess(report.index('2017:01:02'), report.index('2019:03:01'))
        self.assertLess(report.index('2019:03:01'), report.index('2021:11:11'))
        self.assertLess(report.index('2021:11:11'), report.index('2022:02:03'))
        self.assertIn('## 无时间信息的照片（1 张）', report)
        self.assertIn('- plain.png', report)
        self.assert_no_unknown(report)

    def test_non_string_date_and_malformed_gps_do_not_crash(self):
        class WeirdDate:
            def __str__(self):
                return '2016:04:05 06:07:08'

        def open_image(path):
            return FakeImage(exif={
                36867: WeirdDate(),
                34853: {
                    2: ((10, 1),),
                    4: ((20, 1), (0, 1), (0, 1)),
                },
            })

        with _fake_pillow(open_image):
            info = photo_analyzer.get_exif_data('/pics/odd.jpg')
        self.assertEqual(info['file'], 'odd.jpg')
        self.assertEqual(info['date_taken'], '2016:04:05 06:07:08')
        self.assertNotIn('gps', info)

        with self.assertRaises(ZeroDivisionError):
            photo_analyzer._convert_to_degrees(((10, 0), (0, 1), (0, 1)))
        with self.assertRaises(ValueError):
            photo_analyzer._convert_to_degrees((1, 2))
        with self.assertRaises(ValueError):
            photo_analyzer._convert_to_degrees(None)
        self.assertAlmostEqual(
            photo_analyzer._convert_to_degrees(((10, 1), (30, 1), (0, 1))),
            10.5,
        )

        class NanComponent:
            def __float__(self):
                return float('nan')

        with self.assertRaises(ValueError):
            photo_analyzer._convert_to_degrees((NanComponent(), 0, 0))

    def test_sorted_listing_is_deterministic(self):
        png = minimal_png_bytes()
        self.write('photos/b/a.png', png)
        self.write('photos/m.PNG', png)
        self.write('photos/a/z.png', png)
        self.write('photos/a/readme.txt', b'skip')
        self.write('photos/海边.jpg', b'\xff\xd8not-really')
        output = self.root / 'sorted.md'
        first = self.run_main(self.root / 'photos', output)
        second = self.run_main(self.root / 'photos', output)
        self.assertEqual(first, second)
        undated = [
            line[2:] for line in first.splitlines()
            if line.startswith('- ') and not line.startswith('- **')
        ]
        self.assertEqual(undated, ['z.png', 'a.png', 'm.PNG', '海边.jpg'])
        self.assert_no_unknown(first)
        self.assertNotIn('readme.txt', first)

    def test_cli_missing_directory_and_empty_directory(self):
        missing = self.root / 'no-such-dir'
        output = self.root / 'missing.md'
        proc = self.run_cli(missing, output)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('目录不存在', proc.stderr)
        self.assertIn(str(missing), proc.stderr)
        self.assertFalse(output.exists())

        not_dir = self.write('file.png', minimal_png_bytes())
        proc = self.run_cli(not_dir, output)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('目录不存在', proc.stderr)

        empty = self.root / 'empty'
        empty.mkdir()
        empty_output = self.root / 'out' / 'empty.md'
        proc = self.run_cli(empty, empty_output)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = empty_output.read_text(encoding='utf-8')
        self.assertIn('总照片数：0', report)
        self.assertIn('有时间信息：0', report)
        self.assertNotIn('无时间信息的照片', report)
        self.assert_no_unknown(report)

    @unittest.skipUnless(_has_pillow(), 'Pillow is not installed')
    def test_real_pillow_exif_timeline(self):
        from PIL import Image
        from PIL.TiffImagePlugin import IFDRational

        plain = self.write('real/plain.png', minimal_png_bytes())
        info = photo_analyzer.get_exif_data(str(plain))
        self.assertEqual(info['file'], 'plain.png')
        self.assertNotIn('date_taken', info)
        self.assertNotIn('error', info)
        self.assertNotIn('gps', info)

        wedding = self.root / 'real' / 'wedding.jpg'
        image = Image.new('RGB', (4, 4), 'white')
        exif = image.getexif()
        exif[36867] = b'2018:07:04 18:30:00'
        exif[271] = 'Canon'
        exif[272] = '5D'
        exif[34853] = {
            1: 'N',
            2: (IFDRational(39, 1), IFDRational(54, 1), IFDRational(0, 1)),
            3: 'E',
            4: (IFDRational(116, 1), IFDRational(23, 1), IFDRational(30, 1)),
        }
        image.save(wedding, format='JPEG', exif=exif)
        info = photo_analyzer.get_exif_data(str(wedding))
        self.assertEqual(info['file'], 'wedding.jpg')
        self.assertEqual(info['date_taken'], '2018:07:04 18:30:00')
        self.assertAlmostEqual(info['gps']['lat'], 39.9)
        self.assertAlmostEqual(info['gps']['lon'], 116 + 23 / 60 + 30 / 3600)

        bad_gps = self.root / 'real' / 'bad-gps.jpg'
        image = Image.new('RGB', (2, 2), 'black')
        exif = image.getexif()
        exif[36867] = '2024:08:09 10:11:12'
        exif[271] = 'Nikon'
        exif[34853] = {
            1: 'N',
            2: (IFDRational(1, 0), IFDRational(0, 1), IFDRational(0, 1)),
            3: 'E',
            4: (IFDRational(2, 1), IFDRational(0, 1), IFDRational(0, 1)),
        }
        image.save(bad_gps, format='JPEG', exif=exif)
        info = photo_analyzer.get_exif_data(str(bad_gps))
        self.assertEqual(info['file'], 'bad-gps.jpg')
        self.assertEqual(info['date_taken'], '2024:08:09 10:11:12')
        self.assertNotIn('gps', info)

        corrupt = self.write('real/corrupt.jpg', b'not-a-jpeg')
        info = photo_analyzer.get_exif_data(str(corrupt))
        self.assertEqual(info['file'], 'corrupt.jpg')
        self.assertIn('error', info)
        self.assertNotIn('date_taken', info)

        output = self.root / 'real-report.md'
        report = self.run_main(self.root / 'real', output)
        self.assertIn('- **2018:07:04** — wedding.jpg (GPS: 39.9000, 116.3917)', report)
        self.assertIn('- **2024:08:09** — bad-gps.jpg', report)
        self.assertIn('- plain.png', report)
        self.assertIn('- corrupt.jpg', report)
        self.assertIn('有时间信息：2', report)
        self.assertIn('有位置信息：1', report)
        self.assert_no_unknown(report)
        self.assertNotIn('Pillow 未安装', report)


if __name__ == '__main__':
    unittest.main()
