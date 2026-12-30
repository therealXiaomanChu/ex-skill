"""Hiding a conversation persists locally without deleting its Skill or contact settings."""

import base64
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HAS_WEB = all(find_spec(name) for name in ("fastapi", "httpx"))
if HAS_WEB:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from ex_skill.web_api import router_for


@unittest.skipUnless(HAS_WEB, "Optional FastAPI or httpx is unavailable")
class VisibilityApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="本地 会话 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        for slug in ("lake", "bay"):
            folder = self.base / slug
            (folder / "versions" / "v1").mkdir(parents=True)
            meta = {"slug": slug, "name": "同名", "created_at": "2025-01-01", "version": "v2"}
            for name, text in (("meta.json", json.dumps(meta)), ("memory.md", "一起散步"),
                               ("persona.md", "常用短句"), ("SKILL.md", "旧技能"),
                               ("versions/v1/memory.md", "旧记忆")):
                (folder / name).write_bytes(text.encode("utf-8"))
        model = patch("ex_skill.web_api.Provider.complete")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.restart()

    def tearDown(self):
        self.complete.assert_not_called()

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
            self.assertNotIn(str(self.base), response.text)
        return response.json()

    async def profiles(self):
        rows = (await self.post("list", {}))["profiles"]
        self.assertCountEqual([p["slug"] for p in rows], ["lake", "bay"])
        return {p["slug"]: p for p in rows}

    async def hide(self, hidden, slug="lake"):
        payload = {"slug": slug, "hidden": hidden, "confirmed": True}
        result = await self.post("visibility", payload)
        self.assertEqual(set(result), {"hidden"})
        self.assertIs(result["hidden"], hidden)

    async def test_hidden_same_name_contact_is_still_listed_and_restorable_after_restart(self):
        before = await self.profiles()
        self.assertTrue(all("hidden" not in row for row in before.values()))
        await self.hide(True)
        await self.hide(True)
        self.restart()
        rows = await self.profiles()
        self.assertIs(rows["lake"]["hidden"], True)
        self.assertEqual(rows, dict(before, lake=dict(before["lake"], hidden=True)))
        await self.hide(True, "bay")
        await self.hide(False)
        self.restart()
        self.assertEqual(await self.profiles(), dict(before, bay=dict(before["bay"], hidden=True)))
        await self.hide(False, "bay")
        self.assertEqual(await self.profiles(), before)

    async def test_visibility_never_modifies_archive_history_preview_name_or_remark(self):
        def archive():
            return {p.relative_to(self.base): p.read_bytes() for slug in ("lake", "bay")
                    for p in (self.base / slug).rglob("*") if p.is_file()}

        contact = {"slug": "lake", "mode": "full"}
        await self.post("remark", {"slug": "lake", "remark": "湖畔 🌿", "confirmed": True})
        files = archive()
        preview = await self.post("preview", contact)
        for hidden in (True, False):
            await self.hide(hidden)
            self.restart()
            row = (await self.profiles())["lake"]
            self.assertEqual((row["name"], row["remark"]), ("同名", "湖畔 🌿"))
            self.assertEqual(archive(), files)
            self.assertEqual(await self.post("preview", contact), preview)

    @unittest.skipUnless(find_spec("PIL"), "Optional Pillow is unavailable")
    async def test_visibility_preserves_avatar_and_background(self):
        from PIL import Image

        with Image.new("RGB", (256, 256), "blue") as image, BytesIO() as buf:
            image.save(buf, format="JPEG")
            url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        contact = {"slug": "lake", "confirmed": True}
        avatar = await self.post("avatar", dict(contact, avatar=url))
        background = await self.post("background", dict(contact, background=url))
        for hidden in (True, False):
            await self.hide(hidden)
            self.restart()
            self.assertEqual((await self.profiles())["lake"]["avatar"], avatar["avatar"])
            self.assertEqual(await self.post("get-background", {"slug": "lake"}), background)

    async def test_both_directions_require_explicit_boolean_consent(self):
        for hidden in (True, False):
            before = await self.profiles()
            payload = {"slug": "lake", "hidden": hidden}
            await self.post("visibility", payload, 400)
            for value in (None, False, 1, "true"):
                await self.post("visibility", dict(payload, confirmed=value), 400)
            self.restart()
            self.assertEqual(await self.profiles(), before)
            await self.hide(hidden)

    async def test_rejects_missing_or_coerced_flags_and_invalid_contacts(self):
        data = {"slug": "lake", "confirmed": True}
        await self.post("visibility", data, 400)
        for value in (1, 0, "true", "false", None, [], {}):
            await self.post("visibility", dict(data, hidden=value), 400)
        for slug in ("missing", "../other", "..\\other"):
            await self.post("visibility", dict(data, slug=slug, hidden=True), 400)
        self.assertTrue(all("hidden" not in row for row in (await self.profiles()).values()))

    async def test_reusing_slug_for_new_archive_does_not_hide_new_contact(self):
        await self.hide(True)
        folder = self.base / "lake"
        folder.rename(self.base / ".old")
        folder.mkdir()
        meta = {"name": "同名", "created_at": "2026-01-01", "slug": "lake"}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        self.restart()
        self.assertNotIn("hidden", (await self.profiles())["lake"])
