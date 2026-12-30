#!/usr/bin/env python3
"""Offline stdlib tests for social_parser encoding detection."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "tools" / "social_parser.py"
sys.path.insert(0, str(REPO / "tools"))

import social_parser  # noqa: E402


PHRASE = "微博内容：今天很开心"
GB18030_NOTE = "朋友圈：今天很开心€"


def extract_block(markdown: str, filename: str) -> str:
    header = f"### {filename}\n```\n"
    start = markdown.index(header) + len(header)
    end = markdown.index("\n```", start)
    return markdown[start:end]


class SocialParserEncodingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = self.root / "export"
        self.src.mkdir()
        self.out = self.root / "report.md"

    def tearDown(self):
        for path in (self.src.rglob("*") if self.src.exists() else []):
            try:
                path.chmod(0o755 if path.is_dir() else 0o644)
            except OSError:
                pass
        try:
            self.src.chmod(0o755)
        except OSError:
            pass
        self.tmp.cleanup()

    def _run(self, src=None, out=None):
        return subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--dir",
                str(src or self.src),
                "--output",
                str(out or self.out),
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=str(self.root),
        )

    def test_read_text_auto_gbk_and_gb18030(self):
        gbk = self.src / "weibo.txt"
        gbk.write_bytes((PHRASE + "\nhttps://weibo.com/1").encode("gbk"))
        gb18030 = self.src / "moments.txt"
        gb18030.write_bytes(GB18030_NOTE.encode("gb18030"))

        self.assertEqual(
            social_parser.read_text_auto(gbk),
            PHRASE + "\nhttps://weibo.com/1",
        )
        self.assertEqual(social_parser.read_text_auto(gb18030), GB18030_NOTE)
        self.assertIn("€", social_parser.read_text_auto(gb18030))

    def test_read_text_auto_utf8_bom_and_utf16(self):
        samples = {
            "utf8.txt": PHRASE.encode("utf-8"),
            "utf8_bom.txt": PHRASE.encode("utf-8-sig"),
            "utf16_le_bom.txt": PHRASE.encode("utf-16"),
            "utf16_be_bom.txt": b"\xfe\xff" + PHRASE.encode("utf-16-be"),
            "utf16_le.txt": PHRASE.encode("utf-16-le"),
            "utf16_be.txt": PHRASE.encode("utf-16-be"),
            "utf16_le_ascii.txt": "hello world".encode("utf-16-le"),
            "utf16_be_ascii.txt": "hello world".encode("utf-16-be"),
            "empty.txt": b"",
        }
        expected = {
            "utf8.txt": PHRASE,
            "utf8_bom.txt": PHRASE,
            "utf16_le_bom.txt": PHRASE,
            "utf16_be_bom.txt": PHRASE,
            "utf16_le.txt": PHRASE,
            "utf16_be.txt": PHRASE,
            "utf16_le_ascii.txt": "hello world",
            "utf16_be_ascii.txt": "hello world",
            "empty.txt": "",
        }
        for name, payload in samples.items():
            path = self.src / name
            path.write_bytes(payload)
            text = social_parser.read_text_auto(path)
            self.assertEqual(text, expected[name], name)
            self.assertNotIn("\ufeff", text, name)
            self.assertNotIn("\x00", text, name)

    def test_cli_preserves_chinese_social_exports(self):
        files = {
            "weibo.txt": PHRASE.encode("gbk"),
            "moments.md": GB18030_NOTE.encode("gb18030"),
            "note.json": ('{"text":"%s"}' % PHRASE).encode("utf-8-sig"),
            "share.csv": ("平台,内容\n微博,%s\n" % PHRASE).encode("utf-16"),
            "xiaohongshu.txt": PHRASE.encode("utf-16-le"),
            "be.txt": PHRASE.encode("utf-16-be"),
        }
        for name, payload in files.items():
            (self.src / name).write_bytes(payload)

        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        report = self.out.read_text(encoding="utf-8")

        self.assertIn(PHRASE, report)
        self.assertIn(GB18030_NOTE, report)
        self.assertIn("€", report)
        for name in files:
            self.assertEqual(
                extract_block(report, name).replace("\r\n", "\n"),
                files[name].decode(
                    {
                        "weibo.txt": "gbk",
                        "moments.md": "gb18030",
                        "note.json": "utf-8-sig",
                        "share.csv": "utf-16",
                        "xiaohongshu.txt": "utf-16-le",
                        "be.txt": "utf-16-be",
                    }[name]
                ),
            )
            self.assertNotIn("\ufeff", extract_block(report, name))

    def test_long_file_truncates_on_decoded_characters(self):
        body = ("微" * 4999) + "乙" + ("丙" * 1000)
        self.assertEqual(len(body), 6000)
        self.assertGreater(len(body.encode("utf-8")), 5000)
        self.assertGreater(len(body.encode("gbk")), 5000)

        utf8_path = self.src / "long_utf8.txt"
        gbk_path = self.src / "long_gbk.txt"
        utf16_path = self.src / "long_utf16.txt"
        utf8_path.write_bytes(body.encode("utf-8"))
        gbk_path.write_bytes(body.encode("gbk"))
        utf16_path.write_bytes(body.encode("utf-16-le"))

        # The helper itself returns the full decoded text.
        self.assertEqual(social_parser.read_text_auto(utf8_path), body)
        self.assertEqual(social_parser.read_text_auto(gbk_path), body)
        self.assertEqual(social_parser.read_text_auto(utf16_path), body)

        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stderr, "")
        report = self.out.read_text(encoding="utf-8")
        for name in ("long_utf8.txt", "long_gbk.txt", "long_utf16.txt"):
            preview = extract_block(report, name)
            self.assertEqual(len(preview), 5000, name)
            self.assertEqual(preview, body[:5000], name)
            self.assertEqual(preview[-1], "乙", name)
            self.assertNotIn("丙", preview)

    def test_cli_sorts_files_and_warns_on_unreadable_input(self):
        (self.src / "z.txt").write_bytes("最后".encode("gbk"))
        (self.src / "a.txt").write_bytes(PHRASE.encode("utf-8"))
        (self.src / "m.txt").write_bytes(PHRASE.encode("gb18030"))
        (self.src / "b.png").write_bytes(b"")
        (self.src / "a.jpg").write_bytes(b"")
        locked = self.src / "locked.txt"
        locked.write_bytes(PHRASE.encode("gbk"))
        locked.chmod(0)

        if os.geteuid() == 0:
            self.skipTest("root ignores mode 000")

        hidden = self.src / "hidden"
        hidden.mkdir()
        (hidden / "secret.txt").write_bytes("秘密".encode("gbk"))
        hidden.chmod(0)

        proc = self._run()
        try:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = self.out.read_text(encoding="utf-8")
            self.assertLess(report.index("### a.txt"), report.index("### m.txt"))
            self.assertLess(report.index("### m.txt"), report.index("### z.txt"))
            self.assertLess(report.index("a.jpg"), report.index("b.png"))
            self.assertIn(PHRASE, extract_block(report, "a.txt"))
            self.assertIn("读取失败：", report)
            self.assertIn("警告：", proc.stderr)
            self.assertIn(str(locked), proc.stderr)
            self.assertIn(str(hidden), proc.stderr)
            self.assertNotIn("秘密", report)
        finally:
            hidden.chmod(0o755)
            locked.chmod(0o644)

    def test_undecodable_bytes_warn_and_replace(self):
        bad = self.src / "bad.txt"
        bad.write_bytes(b"\x80")
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            text = social_parser.read_text_auto(bad)
        self.assertIn("\ufffd", text)
        self.assertIn("警告：", stderr.getvalue())
        self.assertIn(str(bad), stderr.getvalue())

        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("警告：", proc.stderr)
        self.assertIn(str(bad), proc.stderr)
        report = self.out.read_text(encoding="utf-8")
        self.assertIn("\ufffd", extract_block(report, "bad.txt"))


if __name__ == "__main__":
    unittest.main()
