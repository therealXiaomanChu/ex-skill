"""Synthetic import requests only. No provider, network, or actual user documents."""

import base64
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError
from ex_skill.storage import Store

HAS_WEB = find_spec("fastapi") is not None
if HAS_WEB:
    from ex_skill.web_api import _execute


def _photo(fmt="JPEG", timestamp="2026:03:04 05:06:07"):
    from PIL import Image
    from PIL.TiffImagePlugin import IFDRational

    exif = Image.Exif()
    if timestamp is not None:
        exif[34665] = {36867: timestamp}
    exif[306] = "2011:01:02 03:04:05"  # File modification date is not the shooting date.
    exif[270] = "PRIVATE photo note"
    coord = tuple(IFDRational(n, 1) for n in (23, 45, 56))
    exif[34853] = {1: "N", 2: coord, 3: "E", 4: coord}
    out = BytesIO()
    Image.new("RGB", (8, 8)).save(out, fmt, exif=exif)
    return out.getvalue()


def _pdf(text="Spring", pages=1, *, encrypted=False, active=False):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    doc = PdfWriter()
    doc.add_metadata({"/Title": "PRIVATE document title"})
    if active:
        doc.root_object[NameObject("/AA")] = DictionaryObject()
    for _ in range(pages):
        page = doc.add_blank_page(width=200, height=200)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            fonts = DictionaryObject({NameObject("/F1"): font})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 10 20 Td ({text}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = stream
    if encrypted:
        doc.encrypt("PRIVATE password")
    out = BytesIO()
    doc.write(out)
    return out.getvalue()


@unittest.skipUnless(HAS_WEB, "optional Web dependencies are absent")
class WebMaterialsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "exes")
        model = patch("ex_skill.web_api.Provider.complete")
        self.addCleanup(model.stop)
        self.addCleanup(model.start().assert_not_called)

    def tearDown(self):
        self.assertFalse(self.store.base_dir.exists())

    def request(self, kind, suffix, raw, target=""):
        return _execute(self.store, "import", {
            "kind": kind, "filename": "PRIVATE export" + suffix, "target": target,
            "data": base64.b64encode(raw).decode("ascii"),
        })

    def rejected(self, *args):
        with self.assertRaises(ExSkillError) as error:
            self.request(*args)
        self.assertNotIn("PRIVATE", str(error.exception))
        self.assertNotIn(str(self.store.base_dir.parent), str(error.exception))
        return str(error.exception)

    @unittest.skipUnless(find_spec("PIL"), "optional Pillow is absent")
    def test_only_original_timestamp_not_position_description_or_filename(self):
        from PIL import features
        for fmt, suffix in [("JPEG", ".jpg"), ("PNG", ".PNG"), ("WEBP", ".webp")]:
            if fmt == "WEBP" and not features.check("webp"):
                continue
            with self.subTest(fmt=fmt):
                self.assertEqual(self.request("photo", suffix, _photo(fmt)),
                                 {"material": "照片拍摄时间：2026-03-04 05:06:07"})

    @unittest.skipUnless(find_spec("PIL"), "optional Pillow is absent")
    def test_missing_invalid_or_spoofed_photo(self):
        for stamp in (None, "2026:02:30 05:06:07", "2026:03:04 05:06:07 PRIVATE"):
            self.rejected("photo", ".jpeg", _photo(timestamp=stamp))
        self.rejected("photo", ".png", _photo("JPEG"))
        self.rejected("photo", ".jpg", b"PRIVATE")

    @unittest.skipUnless(find_spec("pypdf"), "optional pypdf is absent")
    def test_pdf_extracts_only_page_text_in_order(self):
        self.assertEqual(self.request("pdf", ".PDF", _pdf(pages=2)),
                         {"material": "Spring\n\nSpring"})

    @unittest.skipUnless(find_spec("pypdf"), "optional pypdf is absent")
    def test_pdf_rejects_unreadable_or_oversized_without_partial_text(self):
        for raw in (_pdf(""), _pdf(encrypted=True), _pdf(active=True), b"%PDF-1.7 PRIVATE"):
            self.assertIn("粘贴", self.rejected("pdf", ".pdf", raw))
        self.assertIn("50", self.rejected("pdf", ".pdf", _pdf(pages=51)))
        self.assertIn("24000", self.rejected("pdf", ".pdf", _pdf("x" * 24001)))

    def test_worker_fails_closed_and_releases_slot(self):
        with patch("ex_skill.web_materials.subprocess.run",
                   side_effect=[subprocess.TimeoutExpired("PRIVATE", 1), OSError("PRIVATE")]) as run:
            self.assertIn("超时", self.rejected("pdf", ".pdf", b"%PDF-1.7"))
            self.assertIn("粘贴", self.rejected("pdf", ".pdf", b"%PDF-1.7"))
        self.assertEqual(run.call_count, 2)
        self.assertLessEqual(run.call_args.kwargs["timeout"], 8)
        self.assertNotIn("PRIVATE", str(run.call_args.args))

    def test_rejects_wrong_extension_header_and_unavailable_contact_filter(self):
        with patch("ex_skill.web_materials.subprocess.run") as run:
            self.rejected("pdf", ".pdf", b"PRIVATE")
            self.rejected("pdf", ".txt", b"%PDF-1.7")
            self.rejected("pdf", ".pdf", b"%PDF-1.7", "PRIVATE")
            self.rejected("photo", ".jpeg", b"image", "PRIVATE")
            self.rejected("photo", ".svg", b"PRIVATE")
            run.assert_not_called()
