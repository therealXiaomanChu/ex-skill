"""Exercise local SQLite round trips through ASGI. Only synthetic conversations."""

import asyncio
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError


HAS_WEB = all(find_spec(name) for name in ("fastapi", "httpx"))
if HAS_WEB:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from ex_skill.web_api import router_for


KEY = "mock-only-key-not-for-storage"
CONFIG = {"provider": "deepseek", "api_key": KEY}
MODES = ("full", "memory", "persona")


@unittest.skipUnless(HAS_WEB, "Optional FastAPI or httpx is unavailable")
class HistoryApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="旧档案 聊天 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        self.db = self.base / ".ex-skill-history" / "chats.sqlite3"
        for slug in ("lake", "bay"):
            self.make_archive(slug, "2025-01-01")
        model = patch("ex_skill.web_api.Provider.complete", return_value="合成回答")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.restart()

    def make_archive(self, slug, created):
        folder = self.base / slug
        (folder / "versions" / "v1").mkdir(parents=True)
        meta = {"slug": slug, "name": "同名", "created_at": created, "version": "v2"}
        for name, text in (("meta.json", json.dumps(meta)), ("memory.md", "memory-only-token"),
                           ("persona.md", "persona-only-token"), ("SKILL.md", "旧文档"),
                           ("versions/v1/memory.md", "旧记忆")):
            (folder / name).write_bytes(text.encode("utf-8"))

    def restart(self):
        self.app = FastAPI()
        self.app.include_router(router_for(self.base))

    async def post(self, action, payload, expected=200):
        transport = ASGITransport(app=self.app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/" + action, json=payload)
        self.assertIn(response.status_code, (expected,) if isinstance(expected, int) else expected,
                      response.text[:150])
        if response.status_code >= 400:
            self.assertEqual(set(response.json()), {"error"})
            self.assertNotIn(KEY, response.text)
            self.assertNotIn(str(self.base), response.text)
        return response.json()

    async def profiles(self):
        rows = (await self.post("list", {}))["profiles"]
        self.assertCountEqual([p["slug"] for p in rows], ["lake", "bay"])
        return {p["slug"]: p for p in rows}

    async def history(self, slug="lake", mode="full", **kwargs):
        result = await self.post("history", dict(slug=slug, mode=mode, **kwargs))
        self.assertIsInstance(result["epoch"], str)
        self.assertTrue(result["epoch"])
        if result["before"] is not None:
            self.assertIs(type(result["before"]), int)
            self.assertGreater(result["before"], 0)
        lines = result["lines"]
        self.assertEqual([m["role"] for m in lines], ["user", "assistant"] * (len(lines) // 2))
        for line in lines:
            self.assertEqual(set(line), {"role", "content", "at"})
            self.assertIs(type(line["at"]), int)
            self.assertGreater(line["at"], 1_000_000_000_000)
        return result

    async def request(self, slug="lake", mode="full", message="你在吗？"):
        doc = await self.post("preview", {"slug": slug, "mode": mode})
        return dict(slug=slug, mode=mode, message=message, revision=doc["revision"],
                    config=CONFIG, history=[], confirmed=True)

    async def test_restart_isolated_modes_same_display_name_and_truncated_recent(self):
        self.assertNotIn("recent", (await self.profiles())["lake"])
        self.assertEqual((await self.history())["lines"], [])
        self.complete.assert_not_called()
        answer = "🌊" * 100 + "仅出现于正文"
        self.complete.side_effect = ["记忆回答", "另一个人的回答", answer]
        for slug, mode in (("lake", "memory"), ("bay", "persona"), ("lake", "full")):
            await self.post("chat", await self.request(slug, mode, slug + mode))
        self.restart()
        for slug, mode, reply in (("lake", "memory", "记忆回答"),
                                  ("bay", "persona", "另一个人的回答"), ("lake", "full", answer)):
            page = await self.history(slug, mode)
            self.assertEqual([m["content"] for m in page["lines"]], [slug + mode, reply])
            self.assertIsNone(page["before"])
        self.assertEqual((await self.history("lake", "persona"))["lines"], [])
        self.assertEqual((await self.history("bay", "full"))["lines"], [])
        rows = await self.profiles()
        self.assertEqual(rows["lake"]["recent"], {"mode": "full", "content": answer[:100],
                                                   "at": page["lines"][-1]["at"]})
        self.assertEqual(rows["bay"]["recent"]["content"], "另一个人的回答")

    async def test_pages_are_oldest_first_without_split_pairs_or_duplicates(self):
        request = await self.request()
        expected = []
        for i in range(31):
            question, response = f"问{i}", f"答{i}"
            self.complete.return_value = response
            await self.post("chat", dict(request, message=question))
            expected.extend((question, response))
        latest = await self.history()
        self.assertEqual(len(latest["lines"]), 60)
        self.assertIsNotNone(latest["before"])
        await self.post("chat", dict(request, message="翻页中新增的消息"))
        earlier = await self.history(before=latest["before"])
        self.assertIsNone(earlier["before"])
        self.assertEqual([m["content"] for m in earlier["lines"] + latest["lines"]], expected)
        self.assertEqual(earlier["epoch"], latest["epoch"])

    async def test_only_successful_new_pair_is_saved_and_no_implicit_replay(self):
        context = [{"role": "user", "content": "prior-input-private"},
                   {"role": "assistant", "content": "prior-answer-private"}]
        request = await self.request(message="第一条消息")
        self.complete.return_value = "第一条回复"
        result = await self.post("chat", dict(request, history=context))
        self.assertEqual(result["reply"], "第一条回复")
        self.assertEqual(self.complete.call_args.args[0][1:-1], context)
        self.assertTrue(self.db.is_file())
        self.restart()
        self.complete.return_value = "第二条回复"
        await self.post("chat", dict(request, message="第二条消息"))
        sent = self.complete.call_args.args[0]
        self.assertEqual([m["role"] for m in sent], ["system", "user"])
        self.assertNotIn("第一条", str(sent))
        page = await self.history()
        self.assertEqual([m["content"] for m in page["lines"]],
                         ["第一条消息", "第一条回复", "第二条消息", "第二条回复"])
        conn = sqlite3.connect(self.db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            dump = "\n".join(conn.iterdump())
        finally:
            conn.close()
        for secret in (KEY, "memory-only-token", "persona-only-token", *(m["content"] for m in context)):
            self.assertNotIn(secret, dump)
            for file in self.db.parent.glob("chats.sqlite3*"):
                self.assertNotIn(secret.encode(), file.read_bytes())

    async def test_failed_or_unapproved_turn_adds_no_partial_message(self):
        request = await self.request()
        await self.post("chat", dict(request, confirmed=False), 400)
        self.complete.assert_not_called()
        self.complete.side_effect = ExSkillError("未收到完整回复。")
        await self.post("chat", request, 400)
        self.assertEqual((await self.history())["lines"], [])
        self.assertNotIn("recent", (await self.profiles())["lake"])

    async def test_hide_keeps_history_and_clear_only_removes_one_mode(self):
        await self.post("chat", await self.request(mode="memory"))
        await self.post("chat", await self.request())
        full, memory = await self.history(), await self.history(mode="memory")
        for value in (True, False):
            await self.post("visibility", {"slug": "lake", "hidden": value, "confirmed": True})
            self.restart()
            row = (await self.profiles())["lake"]
            self.assertEqual("recent" in row, not value)
            self.assertEqual(await self.history(), full)
        result = await self.post("clear-history", {"slug": "lake", "mode": "full", "confirmed": True})
        self.assertEqual(result, {"ok": True})
        self.restart()
        fresh = await self.history()
        self.assertEqual(fresh["lines"], [])
        self.assertNotEqual(fresh["epoch"], full["epoch"])
        self.assertEqual(await self.history(mode="memory"), memory)
        self.assertEqual((await self.profiles())["lake"]["recent"]["mode"], "memory")

    async def test_deleting_all_modes_hides_only_selected_conversation_preserving_skill(self):
        folder = self.base / "lake"
        original = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        await self.post("remark", {"slug": "lake", "remark": "邻居", "confirmed": True})
        for mode in MODES:
            await self.post("chat", await self.request(mode=mode))
        await self.post("chat", await self.request("bay"))
        result = await self.post("delete-history", {"slug": "lake", "confirmed": True})
        self.assertEqual(result, {"ok": True})
        self.restart()
        for mode in MODES:
            self.assertEqual((await self.history(mode=mode))["lines"], [])
        rows = await self.profiles()
        self.assertIs(rows["lake"]["hidden"], True)
        self.assertNotIn("recent", rows["lake"])
        self.assertEqual(rows["lake"]["remark"], "邻居")
        self.assertEqual(len((await self.history("bay"))["lines"]), 2)
        self.assertIn("recent", rows["bay"])
        self.assertEqual({p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}, original)

    async def test_mutations_require_true_and_read_cursors_are_strict(self):
        await self.post("chat", await self.request())
        previous = await self.history()
        for action, data in (("clear-history", {"slug": "lake", "mode": "full"}),
                             ("delete-history", {"slug": "lake"})):
            await self.post(action, data, 400)
            for bad in (0, 1, "true", False, None):
                await self.post(action, dict(data, confirmed=bad), 400)
        for bad in (0, -1, "1", True, 2.5):
            await self.post("history", {"slug": "lake", "mode": "full", "before": bad}, 400)
        for slug in ("../other", "unknown"):
            await self.post("history", {"slug": slug, "mode": "full"}, 400)
        self.assertEqual(await self.history(), previous)
        self.assertNotIn("hidden", (await self.profiles())["lake"])

    async def test_recreated_slug_never_inherits_previous_conversation(self):
        await self.post("chat", await self.request())
        (self.base / "lake").rename(self.base / ".old")
        self.make_archive("lake", "2026-01-01")
        self.restart()
        self.assertEqual((await self.history())["lines"], [])
        self.assertNotIn("recent", (await self.profiles())["lake"])

    async def test_late_reply_cannot_restore_deleted_history(self):
        request = await self.request()
        await self.post("chat", request)
        request["epoch"] = (await self.history())["epoch"]
        entered, release = Event(), Event()

        def delayed(messages):
            entered.set()
            if not release.wait(10):
                raise AssertionError("The model call blocked history deletion")
            return "迟到的回答"

        self.complete.side_effect = delayed
        pending = asyncio.create_task(self.post("chat", request, (200, 400, 409)))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 5))
            await self.post("delete-history", {"slug": "lake", "confirmed": True})
        finally:
            release.set()
            await pending
        self.restart()
        self.assertEqual((await self.history())["lines"], [])
        self.assertIs((await self.profiles())["lake"]["hidden"], True)
        self.complete.reset_mock()
        await self.post("chat", request, (400, 409))
        self.complete.assert_not_called()
