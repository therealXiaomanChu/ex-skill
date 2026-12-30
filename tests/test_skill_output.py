"""Check entry-point metadata and failure modes with synthetic profiles."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import skill_writer

try:
    import yaml
except ImportError:
    yaml = None


class SkillOutput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.folder = self.base / 'demo'
        self.folder.mkdir()
        self.output = self.folder / 'SKILL.md'
        self.output.write_bytes(b'original')

    def generate(self, name):
        meta = json.dumps({'name': name, 'profile': []})
        (self.folder / 'meta.json').write_text(meta, encoding='utf-8')
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            skill_writer.combine_skill(str(self.base), 'demo')

    def test_invalid_unicode_preserves_previous_file(self):
        with self.assertRaises(SystemExit):
            self.generate('\ud800')
        self.assertEqual(self.output.read_bytes(), b'original')

    def test_failed_install_leaves_previous_file_and_no_temp(self):
        with patch.object(skill_writer.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(SystemExit):
                self.generate('demo')
        self.assertEqual(self.output.read_bytes(), b'original')
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ['SKILL.md', 'meta.json'])

    @unittest.skipIf(yaml is None, 'optional PyYAML')
    def test_entry_point_hint_is_text(self):
        front = (ROOT / 'SKILL.md').read_text(encoding='utf-8').split('---\n', 2)[1]
        self.assertEqual(yaml.safe_load(front)['argument-hint'], '[ex-name-or-slug]')

    @unittest.skipIf(yaml is None, 'optional PyYAML')
    def test_unusual_names_stay_single_strings(self):
        for name in ('A: B # C', 'yes', '001', '2026-12-30', '小满\nfield: value', '[name]', '🌷'):
            with self.subTest(name=name):
                self.generate(name)
                front = self.output.read_text(encoding='utf-8').split('---\n', 2)[1]
                self.assertEqual(yaml.safe_load(front), {
                    'name': 'ex-demo', 'description': name, 'user-invocable': True,
                })
