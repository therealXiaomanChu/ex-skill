"""Small, synthetic media fixtures. No personal photos or posts required."""
from pathlib import Path
import sys
import tempfile
import unittest
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import photo_analyzer as photos
import social_parser as social


class MediaBoundaries(unittest.TestCase):
    def test_reject_out_of_range_gps_without_losing_date(self):
        for lat, lon in (((120, 0, 0), (0, 0, 0)), ((30, 60, 0), (30, 0, 0)),
                         ((30, 0, 0), (180, 0, 1)), ((0, 0, -1), (0, 0, 0))):
            with self.subTest(lat=lat, lon=lon):
                record = {'date_taken': '2026:01:01 12:00:00'}
                photos._attach_gps(record, {'GPSLatitude': lat, 'GPSLongitude': lon}, {})
                self.assertEqual(record, {'date_taken': '2026:01:01 12:00:00'})

    def test_keep_legal_gps_limits(self):
        record = {}
        photos._attach_gps(record, {'GPSLatitude': (90, 0, 0), 'GPSLatitudeRef': 'S',
                                    'GPSLongitude': (180, 0, 0), 'GPSLongitudeRef': 'W'}, {})
        self.assertEqual(record['gps'], {'lat': -90, 'lon': -180})

    def test_ignore_external_file_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'posts'
            folder.mkdir()
            outside = folder.parent / 'outside.txt'
            outside.write_text('unrelated', encoding='utf-8')
            try:
                (folder / 'alias.txt').symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest('No symlink support')
            self.assertEqual(social.scan_directory(str(folder))['texts'], [])

    def test_repeated_runs_do_not_import_previous_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / 'preview.md'
            (Path(tmp) / 'post.txt').write_text('hello', encoding='utf-8')
            cmd = [sys.executable, social.__file__, '--dir', tmp, '--output', str(report)]
            subprocess.run(cmd, check=True, capture_output=True)
            first = report.read_bytes()
            subprocess.run(cmd, check=True, capture_output=True)
            self.assertEqual(first, report.read_bytes())

    def test_preview_does_not_corrupt_a_split_final_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'long.txt'
            body = 'a' + '微笑🌷' * 10000
            for codec in ('utf-8', 'utf-16', 'gb18030'):
                with self.subTest(codec=codec):
                    path.write_bytes(body.encode(codec))
                    preview = social.read_text_auto(path, preview=True)
                    self.assertEqual(preview[:5000], body[:5000])
                    self.assertLess(len(preview), len(body))

    def test_do_not_overwrite_original_media_with_report(self):
        for script, name in ((social, 'notes.txt'), (photos, 'image.jpg')):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                original = Path(tmp) / name
                original.write_bytes(b'source data')
                cmd = [sys.executable, script.__file__, '--dir', tmp, '--output', str(original)]
                result = subprocess.run(cmd, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(original.read_bytes(), b'source data')
