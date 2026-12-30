"""Local contact avatars using synthetic JPEGs, temporary v1 archives and ASGI."""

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
SIZE = (256, 256)


def picture(color="red", *, size=SIZE, fmt="JPEG"):
    buf = BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(buf, format=fmt)
    return PREFIX + base64.b64encode(buf.getvalue()).decode("ascii")


@unittest.skipUnless(HAS_DEPS, "Optional Pillow, FastAPI or httpx is unavailable")
class AvatarApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="旧版 头像 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        self.avatars = self.base / ".ex-skill-avatars"
        for slug in ("lake", "forest"):
            folder = self.base / slug
            (folder / "versions" / "v1").mkdir(parents=True)
            meta = {"name": "同名", "slug": slug, "version": "v2", "extra": "旧版自定义字段"}
            for name, value in (("meta.json", json.dumps(meta)), ("memory.md", "一起郊游"),
                                ("persona.md", "常说短句"), ("SKILL.md", "原始文档"),
                                ("versions/v1/memory.md", "旧记忆")):
                (folder / name).write_text(value, encoding="utf-8")
        mock = patch("ex_skill.web_api.Provider.complete", return_value="合成回复")
        self.complete = mock.start()
        self.addCleanup(mock.stop)
        self.restart()

    def restart(self):
        self.app = FastAPI()
        self.app.include_router(router_for(self.base))

    async def post(self, action, payload, expected=200):
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url="http://testserver") as client:
            response = await client.post("/api/" + action, json=payload)
        self.assertEqual(response.status_code, expected, response.text)
        if expected == 400:
            self.assertEqual(set(response.json()), {"error"})
            self.assertNotIn(PREFIX, response.text)
            self.assertNotIn(str(self.base), response.text)
        return response.json()

    async def profiles(self):
        result = await self.post("list", {})
        self.assertCountEqual([p["slug"] for p in result["profiles"]], ["lake", "forest"])
        return {p["slug"]: p for p in result["profiles"]}

    async def change(self, avatar, slug="lake"):
        result = await self.post("avatar", {"slug": slug, "confirmed": True, "avatar": avatar})
        self.assertEqual(set(result), {"avatar"})
        url = result["avatar"]
        if avatar:
            self.assertTrue(url.startswith(PREFIX))
            raw = base64.b64decode(url[len(PREFIX):], validate=True)
            with Image.open(BytesIO(raw)) as image:
                self.assertEqual((image.format, image.size), ("JPEG", SIZE))
                image.load()
        else:
            self.assertEqual(url, "")
        return url

    async def test_same_name_profiles_are_independent_across_restarts_and_reset(self):
        before = await self.profiles()
        self.assertNotIn("avatar", before["lake"])
        red = await self.change(picture("red"))
        blue = await self.change(picture("blue"), "forest")
        self.assertNotEqual(red, blue)
        self.restart()
        profiles = await self.profiles()
        self.assertEqual(profiles["lake"], dict(before["lake"], avatar=red))
        self.assertEqual(profiles["forest"], dict(before["forest"], avatar=blue))
        await self.change("")
        self.restart()
        self.assertEqual(await self.profiles(), {"lake": before["lake"], "forest": profiles["forest"]})
        self.complete.assert_not_called()

    async def test_avatar_replace_and_clear_leave_legacy_files_untouched(self):
        def snapshot():
            return {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob("*")
                    if self.avatars not in p.parents and p.is_file()}

        initial = snapshot()
        red = await self.change(picture())
        self.assertTrue(any(p.is_file() for p in self.avatars.rglob("*")))
        blue = await self.change(picture("blue"))
        self.assertNotEqual(red, blue)
        self.assertEqual((await self.profiles())["lake"]["avatar"], blue)
        self.assertEqual(snapshot(), initial)
        await self.change("")
        self.assertFalse(any(p.is_file() for p in self.avatars.rglob("*")))
        self.assertEqual(snapshot(), initial)
        self.complete.assert_not_called()

    async def test_reused_slug_cannot_inherit_another_archives_photo(self):
        folder = self.base / "lake"
        (folder / "meta.json").write_text(json.dumps({"name": "旧", "created_at": "2025-01-01"}))
        first = await self.change(picture())
        (folder / "meta.json").write_text(json.dumps({"name": "重命名", "created_at": "2025-01-01"}))
        self.assertEqual((await self.profiles())["lake"]["avatar"], first)
        folder.rename(self.base / ".old-archive")
        folder.mkdir()
        (folder / "meta.json").write_text(json.dumps({"name": "新", "created_at": "2026-01-01"}))
        self.restart()
        self.assertNotIn("avatar", (await self.profiles())["lake"])
        self.complete.assert_not_called()

    async def test_confirmation_is_required_for_both_change_and_clear(self):
        original = await self.change(picture())
        for value in ("", picture("blue")):
            payload = {"slug": "lake", "avatar": value}
            await self.post("avatar", payload, 400)
            for flag in (False, None, 1, "true"):
                await self.post("avatar", dict(payload, confirmed=flag), 400)
        self.assertEqual((await self.profiles())["lake"]["avatar"], original)
        self.complete.assert_not_called()

    async def test_invalid_images_and_missing_profiles_cannot_replace_a_photo(self):
        original = await self.change(picture())
        payload = {"slug": "lake", "confirmed": True}
        for value in (None, [], PREFIX + "***", PREFIX + "SGVsbG8=", picture(fmt="PNG"),
                      picture(size=(256, 255)), picture(size=(257, 256)),
                      "data:image/png;base64," + original[len(PREFIX):]):
            await self.post("avatar", dict(payload, avatar=value), 400)
        for slug in ("missing", "../other", "..\\other"):
            await self.post("avatar", dict(payload, slug=slug, avatar=picture()), 400)
        self.assertEqual((await self.profiles())["lake"]["avatar"], original)
        self.complete.assert_not_called()

    async def test_photo_never_enters_preview_model_prompt_or_history(self):
        profile = {"slug": "lake", "mode": "full"}
        before = await self.post("preview", profile)
        image = await self.change(picture())
        self.assertEqual(await self.post("preview", profile), before)
        self.complete.assert_not_called()
        request = dict(profile, confirmed=True, revision=before["revision"], message="你好",
                       config={"provider": "ollama"}, history=[])
        await self.post("chat", request)
        self.complete.assert_called_once()
        messages = self.complete.call_args.args[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertIn(before["preview"], messages[0]["content"])
        self.assertEqual(messages[1]["content"], "你好")
        for private in (image[len(PREFIX):], "data:image/", ".ex-skill-avatars", "旧版自定义字段"):
            self.assertNotIn(private, str(messages))
