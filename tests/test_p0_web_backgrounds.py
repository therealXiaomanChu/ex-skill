"""Background settings use only synthetic pictures and temporary Skill archives."""

import asyncio
import base64
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HAS_DEPS = all(find_spec(name) for name in ("PIL", "fastapi", "httpx"))
if HAS_DEPS:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from PIL import Image

    from ex_skill.web_api import router_for


PREFIX = "data:image/jpeg;base64,"
LIMIT = 3 * 1024 * 1024
PRIVATE = "private-synthetic-camera"


def url(raw):
    return PREFIX + base64.b64encode(raw).decode("ascii")


def picture(color="red", size=(240, 360), fmt="JPEG"):
    with Image.new("RGB", size, color) as image, BytesIO() as output:
        exif = Image.Exif()
        exif[270] = PRIVATE
        image.save(output, format=fmt, exif=exif.tobytes())
        return output.getvalue()


def padded_jpeg(length):
    """Add valid comment segments so a size check, not corruption, decides acceptance."""
    raw = picture()
    remaining = length - len(raw)
    segments = []
    while remaining:
        size = min(60_000, remaining)
        segments.append(b"\xff\xfe" + (size - 2).to_bytes(2, "big") + b"x" * (size - 4))
        remaining -= size
    return raw[:2] + b"".join(segments) + raw[2:]


@unittest.skipUnless(HAS_DEPS, "Optional Pillow, FastAPI or httpx is unavailable")
class BackgroundApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="联系人 背景 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        self.backgrounds = self.base / ".ex-skill-backgrounds"
        for slug in ("lake", "bay"):
            folder = self.base / slug
            (folder / "versions" / "v1").mkdir(parents=True)
            meta = {"slug": slug, "name": "同名", "created_at": "2025-01-01", "version": "v2"}
            for name, text in (("meta.json", json.dumps(meta)), ("memory.md", "散步"),
                               ("persona.md", "常用短句"), ("SKILL.md", "旧技能"),
                               ("versions/v1/memory.md", "旧记忆")):
                (folder / name).write_bytes(text.encode("utf-8"))
        model = patch("ex_skill.web_api.Provider.complete", return_value="合成回答")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.restart()

    def restart(self):
        self.app = FastAPI()
        self.app.include_router(router_for(self.base))

    async def post(self, action, payload, expected=200):
        transport = ASGITransport(app=self.app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/" + action, json=payload)
        self.assertEqual(response.status_code, expected, response.text[:120])
        if expected == 400:
            self.assertEqual(set(response.json()), {"error"})
            for sensitive in (PREFIX, PRIVATE, str(self.base)):
                self.assertNotIn(sensitive, response.text)
        return response.json()

    async def read(self, slug="lake"):
        data = await self.post("get-background", {"slug": slug})
        self.assertEqual(set(data), {"background"})
        return data["background"]

    async def change(self, value, slug="lake"):
        payload = {"slug": slug, "confirmed": True, "background": value}
        data = await self.post("background", payload)
        self.assertEqual(set(data), {"background"})
        self.assertEqual(data["background"], await self.read(slug))
        if value:
            self.assertTrue(data["background"].startswith(PREFIX))
        else:
            self.assertEqual(data["background"], "")
        return data["background"]

    async def test_default_is_read_only_and_same_name_profiles_survive_restart(self):
        self.assertEqual(await self.read(), "")
        self.assertFalse(self.backgrounds.exists())
        red = await self.change(url(picture()))
        self.assertEqual(await self.read("bay"), "")
        blue = await self.change(url(picture("blue")), "bay")
        self.assertNotEqual(red, blue)
        self.restart()
        self.assertEqual(await self.read(), red)
        self.assertEqual(await self.read("bay"), blue)
        await self.change("")
        self.restart()
        self.assertEqual(await self.read(), "")
        self.assertEqual(await self.read("bay"), blue)
        self.complete.assert_not_called()

    async def test_no_changes_to_archives_avatars_remarks_or_list(self):
        await self.post("avatar", {"slug": "lake", "confirmed": True,
                                   "avatar": url(picture("blue", (256, 256)))})
        await self.post("remark", {"slug": "lake", "confirmed": True, "remark": "小湖"})
        initial = await self.post("list", {})

        def other_files():
            return {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob("*")
                    if self.backgrounds not in p.parents and p.is_file()}

        before = other_files()
        await self.change(url(picture()))
        self.assertTrue(any(p.is_file() for p in self.backgrounds.rglob("*")))
        self.assertEqual(await self.post("list", {}), initial)
        self.assertEqual(other_files(), before)
        await self.change("")
        self.assertFalse(any(p.is_file() for p in self.backgrounds.rglob("*")))
        self.assertEqual(await self.post("list", {}), initial)
        self.assertEqual(other_files(), before)
        self.complete.assert_not_called()

    async def test_reencoding_preserves_dimensions_strips_exif_and_respects_limits(self):
        for size in ((1, 1920), (1920, 1), (420, 640)):
            with self.subTest(size=size):
                original = picture(size=size)
                self.assertIn(PRIVATE.encode(), original)
                saved = await self.change(url(original))
                raw = base64.b64decode(saved[len(PREFIX):], validate=True)
                self.assertNotIn(PRIVATE.encode(), raw)
                with Image.open(BytesIO(raw)) as image:
                    image.load()
                    self.assertEqual((image.format, image.size), ("JPEG", size))
                    self.assertFalse(image.getexif())
                for file in self.backgrounds.rglob("*"):
                    if file.is_file():
                        self.assertNotIn(PRIVATE.encode(), file.read_bytes())

    async def test_original_bytes_are_bounded_before_normalizing(self):
        def encoded(size):
            raw = padded_jpeg(size)
            self.assertEqual(len(raw), size)
            return url(raw)
        previous = await self.change(await asyncio.to_thread(encoded, LIMIT))
        oversized = await asyncio.to_thread(encoded, LIMIT + 1)
        payload = {"slug": "lake", "confirmed": True, "background": oversized}
        await self.post("background", payload, 400)
        self.assertEqual(await self.read(), previous)

    async def test_cancellation_missing_field_and_non_boolean_confirmation_leave_previous_image(self):
        original = await self.change(url(picture()))
        await self.post("background", {"slug": "lake", "confirmed": True}, 400)
        for value in ("", url(picture("blue"))):
            payload = {"slug": "lake", "background": value}
            await self.post("background", payload, 400)
            for flag in (False, 1, None, "true"):
                await self.post("background", dict(payload, confirmed=flag), 400)
        self.assertEqual(await self.read(), original)
        self.complete.assert_not_called()

    async def test_invalid_inputs_and_unknown_contacts_do_not_replace_current_value(self):
        original = await self.change(url(picture()))
        data = {"slug": "lake", "confirmed": True}
        for invalid in (None, [], " ", PREFIX + "***", url(b"invalid"), url(picture()[:-2]),
                        url(picture(fmt="PNG")), url(picture(size=(1921, 1))),
                        url(picture(size=(1, 1921))), "data:image/png;base64," + original[len(PREFIX):]):
            await self.post("background", dict(data, background=invalid), 400)
        for slug in ("missing", "../other", "..\\other"):
            await self.post("get-background", {"slug": slug}, 400)
            await self.post("background", dict(data, slug=slug, background=original), 400)
        self.assertEqual(await self.read(), original)
        self.complete.assert_not_called()

    async def test_reused_slug_gets_no_previous_background(self):
        await self.change(url(picture()))
        folder = self.base / "lake"
        folder.rename(self.base / ".old")
        folder.mkdir()
        meta = {"slug": "lake", "name": "同名", "created_at": "2026-01-01"}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        self.restart()
        self.assertEqual(await self.read(), "")

    async def test_background_does_not_enter_preview_or_chat(self):
        profile = {"slug": "lake", "mode": "full"}
        before = await self.post("preview", profile)
        saved = await self.change(url(picture()))
        self.assertEqual(await self.post("preview", profile), before)
        self.complete.assert_not_called()
        await self.post("chat", dict(profile, revision=before["revision"], message="你好",
                                     config={"provider": "ollama"}, confirmed=True, history=[]))
        self.complete.assert_called_once()
        sent = self.complete.call_args.args[0]
        self.assertEqual([m["role"] for m in sent], ["system", "user"])
        self.assertIn(before["preview"], sent[0]["content"])
        for field in (saved[len(PREFIX):], PRIVATE, "data:image/", ".ex-skill-backgrounds"):
            self.assertNotIn(field, str(sent))
