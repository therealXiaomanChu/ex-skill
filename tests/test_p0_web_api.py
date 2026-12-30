"""Business routes via an in-process ASGI client and a synthetic model."""

import asyncio
import base64
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError


HAS_WEB = find_spec("fastapi") and find_spec("httpx")
if HAS_WEB:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from ex_skill.web_api import router_for


IDENTITY = {"slug": "lake", "name": "小蓝"}
FIELDS = {"memory": "三月在湖边散步", "persona": "习惯用短句"}
CONFIG = {"provider": "ollama", "base_url": "", "model": "", "api_key": ""}
GENERATE = dict(IDENTITY, material="合成私人资料", config=CONFIG, confirmed=True)
SAVE = dict(IDENTITY, **FIELDS, confirmed=True)
TURN = [{"role": "user", "content": "前一句"}, {"role": "assistant", "content": "前一答"}]
TEST_KEY = "mock-key-never-display"


def upload(text, kind="wechat", filename="聊天 记录.csv"):
    data = base64.b64encode(text.encode()).decode("ascii")
    target = "" if kind == "notes" else IDENTITY["name"]
    return {"kind": kind, "filename": filename, "target": target, "data": data}


@unittest.skipUnless(HAS_WEB, "Optional FastAPI and httpx dependencies unavailable")
class WebApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="本地 项目 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        model = patch("ex_skill.web_api.Provider.complete", return_value="你好")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.app = FastAPI()
        self.app.include_router(router_for(self.base))

    async def _request(self, action, payload):
        transport = ASGITransport(app=self.app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            return await client.post("/api/" + action, json=payload)

    def post(self, action, payload):
        response = asyncio.run(self._request(action, payload))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def rejected(self, action, payload):
        response = asyncio.run(self._request(action, payload))
        self.assertEqual(response.status_code, 400, response.text)
        doc = response.json()
        self.assertEqual(set(doc), {"error"})
        self.assertIsInstance(doc["error"], str)
        self.assertTrue(doc["error"].strip())
        for private in (TEST_KEY, GENERATE["material"], *FIELDS.values(),
                        "其他人的消息", str(self.base)):
            self.assertNotIn(private, doc["error"])

    def preview(self, mode="full"):
        return self.post("preview", {"slug": "lake", "mode": mode})

    def chat(self, mode="full"):
        return {"slug": "lake", "mode": mode, "revision": self.preview(mode)["revision"],
                "config": CONFIG, "history": [], "message": "最近好吗", "confirmed": True}

    def test_sidebar_requires_confirmed_boolean_and_defaults_to_expanded(self):
        self.assertIs(self.post("list", {})["sidebar_collapsed"], False)
        self.rejected("sidebar", {"collapsed": True})
        self.rejected("sidebar", {"confirmed": 1, "collapsed": True})
        for invalid in (None, 0, 1, "true", [], {}):
            self.rejected("sidebar", {"confirmed": True, "collapsed": invalid})
        self.assertFalse(self.base.exists())

    def test_sidebar_survives_restart_and_is_independent_of_model_and_profiles(self):
        self.post("save", SAVE)
        self.post("save-settings", {"confirmed": True, "config": CONFIG})
        model = self.base / ".ex-skill-settings" / "model.json"
        original = model.read_bytes()
        profiles = self.post("list", {})["profiles"]
        with patch("ex_skill.web_settings._vault") as vault:
            for collapsed in (True, False):
                result = self.post("sidebar", {"confirmed": True, "collapsed": collapsed})
                self.assertEqual(result, {"collapsed": collapsed})
                self.app = FastAPI()
                self.app.include_router(router_for(self.base))
                restored = self.post("list", {})
                self.assertIs(restored["sidebar_collapsed"], collapsed)
                self.assertEqual(restored["profiles"], profiles)
                self.assertEqual(model.read_bytes(), original)
            vault.assert_not_called()
        self.complete.assert_not_called()

    def test_invalid_sidebar_preference_cannot_hide_contacts_or_follow_links(self):
        self.post("save", SAVE)
        payload = {"confirmed": True, "collapsed": True}
        self.post("sidebar", payload)
        path = self.base / ".ex-skill-settings" / "sidebar.json"
        path.write_bytes(b"corrupt")
        result = self.post("list", {})
        self.assertIs(result["sidebar_collapsed"], False)
        self.assertEqual(result["profiles"][0]["slug"], "lake")
        self.post("sidebar", payload)
        self.assertIs(self.post("list", {})["sidebar_collapsed"], True)
        outside = self.base.parent / "outside.json"
        path.rename(outside)
        try:
            path.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.assertIs(self.post("list", {})["sidebar_collapsed"], False)
        self.rejected("sidebar", {"confirmed": True, "collapsed": False})
        self.assertTrue(path.is_symlink())
        self.assertEqual(outside.read_bytes(), b"true")

    def test_upload_selects_exact_sender_and_rejects_inferred_identity(self):
        csv = "NickName,IsSender,StrContent\n小蓝鲸,0,其他人的消息\n小蓝,1,我的消息\n小蓝,0,晚安\n"
        self.assertEqual(self.post("import", upload(csv)), {"material": "晚安"})
        self.rejected("import", upload("IsSender,StrContent\n0,其他人的消息\n"))
        self.rejected("import", dict(upload(csv), target="无人匹配"))
        self.complete.assert_not_called()
        self.assertEqual(self.post("list", {})["profiles"], [])

    def test_qq_and_notes_use_the_same_preview_path(self):
        qq = ("2024-02-01 10:00:00 小蓝(123456)\n午饭\n"
              "2024-02-01 10:00:03 其他人(222222)\n其他人的消息\n")
        self.assertEqual(self.post("import", upload(qq, "qq", "chat.txt")), {"material": "午饭"})
        notes = upload("节选", "notes", "note.md")
        self.assertEqual(self.post("import", notes), {"material": "节选"})
        self.rejected("import", dict(notes, target=IDENTITY["name"]))
        self.complete.assert_not_called()

    def test_approval_is_boolean_and_separate_for_each_stage(self):
        for action, data in (("generate", GENERATE), ("save", SAVE)):
            self.rejected(action, {k: v for k, v in data.items() if k != "confirmed"})
        for flag in (False, "true", 1, None):
            with self.subTest(flag=flag):
                self.rejected("generate", dict(GENERATE, confirmed=flag))
                self.rejected("save", dict(SAVE, confirmed=flag))
        self.assertEqual(self.post("list", {})["profiles"], [])
        self.post("save", SAVE)
        chat = self.chat()
        for flag in (False, "true", 1, None):
            self.rejected("chat", dict(chat, confirmed=flag))
        self.complete.assert_not_called()

    def test_generation_is_a_draft_and_save_uses_reviewed_text(self):
        self.complete.return_value = json.dumps(FIELDS)
        self.assertEqual(self.post("generate", GENERATE), FIELDS)
        self.complete.assert_called_once()
        prompt = self.complete.call_args.args[0][-1]["content"]
        self.assertEqual(json.loads(prompt), {"name": IDENTITY["name"], "material": GENERATE["material"]})
        self.assertEqual(self.post("list", {})["profiles"], [])
        edited = dict(SAVE, memory="改为四月在湖边散步")
        self.assertEqual(self.post("save", edited)["slug"], "lake")
        profiles = self.post("list", {})
        self.assertEqual(Path(profiles["base_dir"]), self.base)
        self.assertEqual([p["slug"] for p in profiles["profiles"]], ["lake"])
        self.assertNotIn(edited["memory"], str(profiles["profiles"]))
        folder = self.base / "lake"
        self.assertIn(edited["memory"], (folder / "SKILL.md").read_text(encoding="utf-8"))
        self.rejected("save", SAVE)
        self.rejected("generate", GENERATE)
        self.complete.assert_called_once()
        self.assertEqual((folder / "memory.md").read_text(encoding="utf-8"), edited["memory"])

    def test_preview_and_actual_chat_use_identical_mode_selection(self):
        self.post("save", SAVE)
        for mode in ("memory", "persona", "full"):
            with self.subTest(mode=mode):
                self.complete.reset_mock()
                preview = self.preview(mode)
                self.assertTrue(preview["revision"])
                fields = FIELDS if mode == "full" else {mode: FIELDS[mode]}
                self.assertEqual(json.loads(preview["preview"]), dict(fields, name=IDENTITY["name"]))
                request = self.chat(mode)
                self.complete.assert_not_called()
                request["history"] = TURN * 6
                self.assertEqual(self.post("chat", request), {"reply": "你好"})
                self.complete.assert_called_once()
                messages = self.complete.call_args.args[0]
                self.assertIn(preview["preview"], messages[0]["content"])
                for field in set(FIELDS) - set(fields):
                    self.assertNotIn(FIELDS[field], messages[0]["content"])
                self.assertEqual(messages[1:-1], request["history"])
                self.assertEqual(messages[-1], {"role": "user", "content": request["message"]})

    def test_stale_revision_cannot_authorize_changed_data_or_mode(self):
        self.post("save", SAVE)
        old = self.chat("memory")
        self.rejected("chat", dict(old, mode="full"))
        (self.base / "lake" / "memory.md").write_text("已改变的记忆", encoding="utf-8")
        self.rejected("chat", old)
        self.assertNotEqual(self.preview("memory")["revision"], old["revision"])
        self.complete.assert_not_called()

    def test_identical_profiles_still_need_separate_review(self):
        self.post("save", SAVE)
        self.post("save", dict(SAVE, slug="twin"))
        request = self.chat()
        twin = self.post("preview", {"slug": "twin", "mode": "full"})
        self.assertEqual(twin["preview"], self.preview()["preview"])
        self.assertNotEqual(twin["revision"], request["revision"])
        self.rejected("chat", dict(request, slug="twin"))
        self.complete.assert_not_called()

    def test_status_slug_special_characters_and_separate_conversations(self):
        self.post("save", SAVE)
        second = dict(SAVE, slug="status", name='阿星 🎐 #1: "A&B"',
                      memory="沿着 <河堤> 散步", persona="喜欢说「嗨」")
        self.post("save", second)
        profiles = self.post("list", {})["profiles"]
        self.assertEqual({p["slug"]: p["name"] for p in profiles},
                         {"status": second["name"], "lake": IDENTITY["name"]})
        lake = dict(self.chat(), message="湖边的约定", history=TURN)
        self.post("chat", lake)
        self.rejected("chat", dict(lake, slug="status"))
        self.complete.assert_called_once()
        other = self.post("preview", {"slug": "status", "mode": "full"})
        self.assertEqual(json.loads(other["preview"]),
                         {k: second[k] for k in ("name", "memory", "persona")})
        text = '中文 & "引号"\n<status> 🌷'
        self.complete.return_value = text
        self.assertEqual(self.post("chat", dict(lake, slug="status", revision=other["revision"],
                                                message=text, history=[])), {"reply": text})
        sent = self.complete.call_args.args[0]
        self.assertEqual(len(sent), 2)
        self.assertIn(other["preview"], sent[0]["content"])
        self.assertEqual(sent[1], {"role": "user", "content": text})
        for value in (IDENTITY["name"], *FIELDS.values(), lake["message"], TURN[0]["content"]):
            self.assertNotIn(value, str(sent))

    def test_partial_old_archive_remains_readable_and_untouched(self):
        old = self.base / "lake"
        old.mkdir(parents=True)
        metadata = json.dumps({"name": "小蓝", "custom": "其他人的消息"})
        (old / "meta.json").write_text(metadata, encoding="utf-8")
        (old / "memory.md").write_text(FIELDS["memory"], encoding="utf-8")
        before = {p.name: p.read_bytes() for p in old.iterdir()}
        self.assertTrue(self.post("list", {})["profiles"][0]["issues"])
        self.assertEqual(json.loads(self.preview("memory")["preview"]),
                         {"name": "小蓝", "memory": FIELDS["memory"]})
        self.rejected("preview", {"slug": "lake", "mode": "full"})
        self.assertEqual({p.name: p.read_bytes() for p in old.iterdir()}, before)
        self.complete.assert_not_called()

    def test_history_must_be_bounded_and_alternate(self):
        self.post("save", SAVE)
        chat = self.chat()
        for history in (TURN * 7, TURN[:1], TURN[::-1], [TURN[0], TURN[0]],
                        [{"role": "system", "content": "系统"}, TURN[1]], "invalid"):
            with self.subTest(history=history):
                self.rejected("chat", dict(chat, history=history))
        self.complete.assert_not_called()

    def test_invalid_payloads_are_rejected_before_model_or_write(self):
        self.rejected("generate", [])
        self.rejected("generate", dict(GENERATE, config=dict(CONFIG, provider="bad", api_key=TEST_KEY)))
        self.rejected("save", dict(SAVE, persona=" "))
        self.rejected("import", dict(upload("私密"), data="***"))
        for bad in ("../other", "..\\other", str(self.base.parent / "absolute")):
            self.rejected("generate", dict(GENERATE, slug=bad))
            self.rejected("save", dict(SAVE, slug=bad))
            self.rejected("preview", {"slug": bad, "mode": "full"})
            self.rejected("import", upload("笔记", "notes", bad + ".txt"))
        self.complete.assert_not_called()
        self.assertEqual(self.post("list", {})["profiles"], [])

    def test_malformed_model_result_and_provider_failure_do_not_create_archives(self):
        self.complete.return_value = "模型泄漏 " + TEST_KEY + GENERATE["material"]
        self.rejected("generate", GENERATE)
        self.complete.side_effect = ExSkillError("模型超时。")
        self.rejected("generate", GENERATE)
        self.assertEqual(self.post("list", {})["profiles"], [])
        self.post("save", SAVE)
        self.rejected("chat", self.chat())
        self.assertEqual(self.complete.call_count, 3)
