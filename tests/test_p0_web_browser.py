"""Opt in with EX_SKILL_BROWSER_TEST=1 to exercise the local UI in Chromium."""

import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch


DEMO = "#contacts button[data-slug='demo']"
OTHER = "#contacts button[data-slug='other']"
REPLY = "合成回复：我们去湖边散步吧。"


def fake_model(messages):
    try:
        data = json.loads(messages[-1]["content"])
    except ValueError:
        data = None
    if isinstance(data, dict) and set(data) == {"name", "material"}:
        return json.dumps({"memory": "五月游湖", "persona": "喜欢用短句"}, ensure_ascii=False)
    return REPLY


@unittest.skipUnless(os.environ.get("EX_SKILL_BROWSER_TEST") == "1",
                     "Set EX_SKILL_BROWSER_TEST=1 to run offline Chromium tests")
class LocalBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import fastapi  # noqa: F401
            import uvicorn
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise unittest.SkipTest("Requires Playwright, FastAPI and Uvicorn")

        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        chromium = shutil.which("chromium") or shutil.which("chromium-browser")
        if not chromium and not Path(driver.chromium.executable_path).is_file():
            raise unittest.SkipTest("No local Chromium installation")
        cls.browser = driver.chromium.launch(
            headless=True, executable_path=chromium or driver.chromium.executable_path,
            args=["--disable-background-networking", "--no-proxy-server",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
        )
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        from ex_skill.storage import Store

        # A fresh data root and origin per test prevent persisted history from
        # affecting the pre-existing first-send and empty-conversation checks.
        tmp = tempfile.TemporaryDirectory(prefix="ex-skill-browser-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        store = Store(self.base)
        store.create("demo", "小蓝", "五月游湖", "喜欢用短句")
        store.create("other", "小绿", "六月爬山", "说话很慢")
        mock = patch("ex_skill.web_api.Provider.complete", side_effect=fake_model)
        self.complete = mock.start()
        self.addCleanup(mock.stop)
        self.blocked = []
        self.sent = []
        self.chat_requests = []
        self.errors = []
        self.start_server()

    def start_server(self):
        import uvicorn
        from ex_skill.web_server import create_server

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        self.origin = f"http://127.0.0.1:{port}"
        app = create_server(self.base, secrets.token_urlsafe(24), port)
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=port, loop="asyncio", lifespan="off",
            ws="none", access_log=False, log_config=None,
        ))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()

        def stop_server():
            server.should_exit = True
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive(), "Local test service did not stop")

        self.stop_server = stop_server
        self.addCleanup(stop_server)
        deadline = time.monotonic() + 5
        while not server.started:
            if not thread.is_alive() or time.monotonic() >= deadline:
                raise RuntimeError("Local test service did not start")
            time.sleep(0.01)

    def open_page(self, width, height, *, empty=False, locale="zh-CN"):
        context = self.browser.new_context(
            viewport={"width": width, "height": height}, service_workers="block", locale=locale,
        )
        self.addCleanup(context.close)

        def local_only(route):
            url = route.request.url
            if not url.startswith(self.origin + "/"):
                self.blocked.append(url)
                return route.abort()
            if url in (self.origin + "/api/chat", self.origin + "/api/generate"):
                self.sent.append(url)
            if url == self.origin + "/api/chat":
                self.chat_requests.append(route.request.post_data_json)
            route.continue_()

        context.route("**/*", local_only)
        page = context.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: self.errors.append(str(error)))
        page.goto(self.origin + "/")
        page.locator("#contacts p" if empty else DEMO).wait_for(state="visible")
        return page

    def tearDown(self):
        self.assertEqual(self.blocked, [])
        self.assertEqual(self.errors, [])

    @staticmethod
    def configure(page):
        page.locator("#settings").click()
        page.locator("#model-settings").click()
        page.locator("#provider").select_option("ollama")
        page.locator("#save-settings").click()
        page.locator("#dialog").wait_for(state="hidden")

    def test_official_preset_and_key_visibility_do_not_follow_provider_changes(self):
        from playwright.sync_api import expect

        page = self.open_page(1100, 800)
        page.locator("#settings").click()
        page.locator("#model-settings").click()
        provider = page.locator("#provider")
        address = page.locator("#url")
        key = page.locator("#key")
        eye = page.locator("#toggle-key")
        provider.select_option("openai")
        expect(address).to_have_value("https://api.openai.com/v1")
        expect(address).to_have_js_property("readOnly", True)
        expect(page.locator("#model")).to_have_value("gpt-5.4-mini")
        expect(key).to_have_attribute("type", "password")
        key.fill("synthetic-key-only")
        for kind in ("text", "password", "text"):
            eye.click()
            expect(key).to_have_attribute("type", kind)
            expect(key).to_have_value("synthetic-key-only")
        provider.select_option("custom")
        expect(address).to_be_editable()
        expect(key).to_have_attribute("type", "password")
        expect(key).to_have_value("")
        provider.select_option("ollama")
        expect(key).to_be_hidden()
        expect(eye).to_be_hidden()
        page.locator("#save-settings").click()
        expect(page.locator("#status")).to_have_text("Ollama 本机")
        self.complete.assert_not_called()

    def test_empty_start_add_contact_then_create_without_a_model(self):
        from playwright.sync_api import expect

        # Keep both synthetic v1 archives intact, start with a separate empty directory.
        self.stop_server()
        self.base = self.base.parent / "clean"
        self.start_server()
        page = self.open_page(375, 740, empty=True)
        expect(page.locator("#contacts .contact-row")).to_have_count(0)
        page.locator("#new").click()
        page.locator("#handle").fill("@local-user")
        page.locator("#add-contact").click()
        expect(page.locator("#name")).to_have_text("@local-user")
        expect(page.locator("#portrait .avatar svg")).to_be_visible()
        expect(page.locator("#messages .bubble")).to_have_count(0)
        expect(page.locator("#fill-profile")).to_have_text("填写资料")
        expect(page.locator("#setup-role")).to_have_text("填写资料")
        expect(page.locator("#details")).to_have_accessible_name("填写资料")
        page.locator("#fill-profile").click()
        expect(page.locator("#dialog-title")).to_have_text("填写资料")
        expect(page.get_by_label("昵称", exact=True)).to_have_id("title")
        expect(page.locator("#body")).to_contain_text("昵称会用在档案和对话中。账号只在本机显示。")
        page.locator("#title").fill("云朵")
        page.locator("#next-basic").click()
        page.locator("#preview-source").click()
        page.locator("#save-profile").click()
        expect(page.locator("#name")).to_have_text("云朵")
        page.reload()
        expect(page.locator(".select-contact")).to_have_count(1)
        page.locator("#search").fill("@local-user")
        page.locator(".select-contact").click()
        self.expect_empty(page.locator("#messages"))
        self.assertFalse(self.sent)
        self.complete.assert_not_called()

    def test_test_connection_and_role_review_are_independent(self):
        from playwright.sync_api import expect

        page = self.open_page(1100, 800)
        page.locator("#settings").click()
        page.locator("#model-settings").click()
        page.locator("#provider").select_option("ollama")
        page.locator("#test-connection").click()
        expect(page.locator(".connection-status")).to_have_text("连接成功")
        self.complete.assert_called_once_with([{"role": "user", "content": "Reply with OK."}])
        page.locator("#save-settings").click()
        page.locator("#new").click()
        page.locator("#handle").fill("123456")
        page.locator("#add-contact").click()
        expect(page.locator("#fill-profile")).to_be_visible()
        page.locator("#message").fill("还没建档的草稿")
        page.locator("#send").click()
        expect(page.locator("#approve-send")).to_be_visible()
        expect(page.locator("#edit-profile")).to_have_count(0)
        page.locator("#close").click()
        page.locator("#fill-profile").click()
        page.locator("#title").fill("云朵")
        page.locator("#impression").fill("爱用短句")
        page.locator("#next-basic").click()
        page.locator("#source").select_option("notes")
        page.locator("#file").set_input_files(dict(name="notes.txt", mimeType="text/plain",
                                                   buffer="五月游湖".encode()))
        page.locator("#append-source").click()
        expect(page.locator("#clip-0")).to_have_value("五月游湖")
        page.locator("#preview-source").click()
        page.locator("#material").fill("审核过的材料")
        self.assertFalse(self.sent)
        page.locator("#generate").click()
        expect(page.locator("#memory")).to_have_value("五月游湖")
        self.assertEqual(json.loads(self.complete.call_args.args[0][-1]["content"]),
                         {"name": "云朵", "material": "审核过的材料"})
        page.locator("#memory").fill("修订后的记忆")
        page.locator("#local-impression").fill("")
        page.locator("#keep-sources").uncheck()
        page.locator("#back-from-draft").click()
        page.locator("#back-to-sources").click()
        page.locator("#clip-0").fill("变化后的片段")
        page.locator("#preview-source").click()
        expect(page.locator("#material")).to_have_value("审核过的材料")
        page.locator("#manual-draft").click()
        expect(page.locator("#memory")).to_have_value("修订后的记忆")
        expect(page.locator("#local-impression")).to_have_value("")
        expect(page.locator("#keep-sources")).not_to_be_checked()
        page.locator("#close").click()
        page.locator("#resume-intake").click()
        expect(page.locator("#memory")).to_have_value("修订后的记忆")
        page.locator("#save-profile").click()
        expect(page.locator("#name")).to_have_text("云朵")
        page.reload()
        expect(page.locator("#status")).to_have_text("Ollama 本机")
        self.assertEqual(self.complete.call_count, 2)

    @staticmethod
    def mode(page, label):
        from playwright.sync_api import expect

        page.locator("#mode").click()
        page.locator("#dialog .choice").filter(has_text=label).click()
        expect(page.locator("#mode")).to_contain_text(label)

    @staticmethod
    def expect_empty(messages):
        from playwright.sync_api import expect

        # Both the loading indicator and the final empty state use .empty.
        expect(messages.locator(".empty")).to_contain_text("AI 模拟对话")
        expect(messages.locator(".bubble")).to_have_count(0)

    def send_turn(self, page, text, *, first=True):
        from playwright.sync_api import expect

        replies = page.locator("#messages").get_by_text(REPLY, exact=True)
        count = replies.count()
        calls = self.complete.call_count
        page.locator("#message").fill(text)
        page.locator("#send").click()
        if first:
            approve = page.locator("#approve-send")
            expect(approve).to_be_visible()
            self.assertEqual(self.complete.call_count, calls)
            self.assertEqual(len(self.chat_requests), calls)
            approve.click()
        expect(replies).to_have_count(count + 1)
        expect(page.locator("#messages")).to_contain_text(text)
        self.assertEqual(self.complete.call_count, calls + 1)
        self.assertEqual(len(self.chat_requests), calls + 1)
        return self.complete.call_args.args[0]

    def test_switch_language_keeps_drafts_content_and_model_context(self):
        from playwright.sync_api import expect

        page = self.open_page(1100, 800, locale="zh-HK")
        html = page.locator("html")
        expect(html).to_have_attribute("lang", "zh-TW")
        expect(page.locator("#search")).to_have_attribute("placeholder", "搜尋聯絡人")
        self.configure(page)
        page.locator(DEMO).click()
        # These match actual UI keys. They must never be translated as labels.
        previous, draft = "修改资料", "保存"
        self.send_turn(page, previous)
        page.locator("#message").fill(draft)
        page.locator("#settings").click()
        page.locator("#language-settings").click()
        expect(page.locator("#lang-auto")).to_be_checked()
        expect(page.locator("input[name=language]")).to_have_count(5)
        page.locator("#lang-ja").check()
        page.locator("#actions .plain").click()
        expect(html).to_have_attribute("lang", "zh-TW")
        for code, label, hint in [("en", "Model settings", "Message…"),
                                  ("zh-CN", "模型设置", "写条消息…"),
                                  ("ja", "モデル設定", "メッセージを入力…")]:
            with self.subTest(code=code):
                page.locator("#language-settings").click()
                page.locator("#lang-" + code).check()
                page.locator("#save-language").click()
                expect(html).to_have_attribute("lang", code)
                expect(page.locator("#model-settings")).to_contain_text(label)
                expect(page.locator("#message")).to_have_attribute("placeholder", hint)
                expect(page.locator("#message")).to_have_value(draft)
                expect(page.locator("#messages")).to_contain_text(previous)
                expect(page.locator("#messages")).to_contain_text(REPLY)
                expect(page.locator("#name")).to_have_text("小蓝")
                self.assertEqual(self.complete.call_count, 1)
        page.locator("#close").click()
        page.locator("#send").click()
        expect(page.locator("#messages").get_by_text(REPLY, exact=True)).to_have_count(2)
        self.assertEqual([m["content"] for m in self.complete.call_args.args[0][1:]],
                         [previous, REPLY, draft])
        self.assertEqual(self.complete.call_count, 2)
        page.reload()
        expect(html).to_have_attribute("lang", "ja")
        expect(page.locator("#status")).to_have_text("Ollama（ローカル）")
        page.locator(DEMO).click()
        expect(page.locator("#messages")).to_contain_text(previous)
        expect(page.locator("#messages")).to_contain_text(draft)
        page.locator("#settings").click()
        page.locator("#language-settings").click()
        expect(page.locator("#lang-ja")).to_be_checked()
        page.locator("#lang-auto").check()
        page.locator("#save-language").click()
        expect(html).to_have_attribute("lang", "zh-TW")
        self.assertEqual(self.complete.call_count, 2)

    def test_mobile_edit_from_japanese_send_review_requires_separate_approval(self):
        from playwright.sync_api import expect

        page = self.open_page(375, 740)
        self.configure(page)
        page.locator(DEMO).click()
        draft = "下次去哪里？"
        page.locator("#message").fill(draft)
        page.locator("#more").click()
        page.locator("#room-settings").click()
        page.locator("#language-settings").click()
        page.locator("#lang-ja").check()
        page.locator("#save-language").click()
        expect(page.locator("#dialog-title")).to_have_text("設定")
        expect(page.locator("#language-settings")).to_contain_text("日本語")
        page.locator("#close").click()
        expect(page.locator("#message")).to_have_value(draft)
        page.locator("#send").click()
        title, body = page.locator("#dialog-title"), page.locator("#body")
        edit = page.locator("#edit-profile")
        expect(title).to_have_text("送信内容の確認")
        expect(edit).to_have_text("プロフィールを編集")
        edit.click()
        expect(title).to_have_text("プロフィールを編集")
        expect(page.locator("#memory")).to_have_value("五月游湖")
        expect(page.locator("#persona")).to_have_value("喜欢用短句")
        page.locator("#memory").fill("未保存的修改")
        page.locator("#actions").get_by_role("button", name="キャンセル", exact=True).click()
        expect(title).to_have_text("送信内容の確認")
        expect(body).to_contain_text("五月游湖")
        edit.click()
        expect(page.locator("#memory")).to_have_value("五月游湖")
        page.locator("#memory").fill("七月看海")
        page.locator("#persona").fill("说话简洁，喜欢反问")
        page.locator("#save-profile").click()
        expect(title).to_have_text("送信内容の確認")
        for text in ("七月看海", "说话简洁，喜欢反问", draft):
            expect(body).to_contain_text(text)
        expect(page.locator("#message")).to_have_value(draft)
        expect(page.locator("#approve-send")).to_have_text("確認して送信")
        self.assertTrue(page.locator("#actions").evaluate("el => el.scrollWidth <= el.clientWidth"))
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()
        page.locator("#approve-send").click()
        expect(page.locator("#messages")).to_contain_text(REPLY)
        self.complete.assert_called_once()
        system, user = self.complete.call_args.args[0]
        self.assertIn("七月看海", system["content"])
        self.assertIn("说话简洁，喜欢反问", system["content"])
        self.assertNotIn("五月游湖", system["content"])
        self.assertEqual(user["content"], draft)

    def test_edit_in_one_mode_keeps_transcripts_and_resets_all_approvals(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        self.configure(page)
        page.locator(DEMO).click()
        self.send_turn(page, "完整模式旧消息")
        self.mode(page, "仅记忆")
        self.send_turn(page, "记忆模式旧消息")
        page.locator("#message").fill("留在输入框里的草稿")
        page.locator("#details").click()
        expect(page.locator("#dialog-title")).to_have_text("人物档案")
        page.locator("#edit-profile").click()
        # Editing reads both originals, even though the preview excludes personality.
        expect(page.locator("#memory")).to_have_value("五月游湖")
        expect(page.locator("#persona")).to_have_value("喜欢用短句")
        page.locator("#persona").fill("修改后的说话风格")
        page.locator("#save-profile").click()
        expect(page.locator("#dialog-title")).to_have_text("人物档案")
        expect(page.locator("#body")).not_to_contain_text("修改后的说话风格")
        page.locator("#close").click()
        expect(page.locator("#message")).to_have_value("留在输入框里的草稿")
        expect(page.locator("#messages")).to_contain_text("记忆模式旧消息")
        self.assertEqual(self.complete.call_count, 2)
        call = self.send_turn(page, "留在输入框里的草稿")
        self.assertEqual(self.chat_requests[-1]["history"], [])
        self.assertNotIn("修改后的说话风格", call[0]["content"])
        self.mode(page, "完整角色")
        expect(page.locator("#messages")).to_contain_text("完整模式旧消息")
        call = self.send_turn(page, "完整模式新消息")
        self.assertEqual(self.chat_requests[-1]["history"], [])
        self.assertIn("修改后的说话风格", call[0]["content"])
        page.reload()
        page.locator(DEMO).click()
        page.locator("#details").click()
        page.locator("#edit-profile").click()
        expect(page.locator("#persona")).to_have_value("修改后的说话风格")
        expect(page.locator("#memory")).to_have_value("五月游湖")
        self.assertEqual(self.complete.call_count, 4)

    def test_reload_and_restart_restore_display_but_not_model_context(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        page.locator(DEMO).click()
        self.configure(page)
        old = ["第一轮合成记忆 527", "第二轮合成记忆 903"]
        self.send_turn(page, old[0])
        call = self.send_turn(page, old[1], first=False)
        self.assertEqual([msg["content"] for msg in call[1:]], [old[0], REPLY, old[1]])
        for restart, text in ((False, "刷新后的第一条消息"), (True, "重启后的第一条消息")):
            with self.subTest(restart=restart):
                if restart:
                    # A different server, token and private browser context must
                    # still be able to recover the same on-disk synthetic archive.
                    page.context.close()
                    self.stop_server()
                    self.start_server()
                    page = self.open_page(1200, 820)
                else:
                    page.reload()
                page.locator(DEMO).click()
                messages = page.locator("#messages")
                for previous in old:
                    expect(messages).to_contain_text(previous)
                expect(messages.get_by_text(REPLY, exact=True)).to_have_count(len(old))
                self.assertEqual(self.complete.call_count, len(old))
                self.configure(page)
                call = self.send_turn(page, text)
                self.assertEqual(self.chat_requests[-1].get("history", []), [])
                self.assertEqual([m["role"] for m in call], ["system", "user"])
                self.assertEqual(call[-1]["content"], text)
                for private in [*old, REPLY]:
                    self.assertNotIn(private, json.dumps(call, ensure_ascii=False))
                old.append(text)

    def test_hide_keeps_history_reset_one_mode_delete_all_modes(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        self.configure(page)
        messages = page.locator("#messages")
        full, memory, other = "完整角色的合成记录", "仅记忆的合成记录", "另一位联系人的记录"
        page.locator(OTHER).click()
        self.send_turn(page, other)
        page.locator(DEMO).click()
        self.send_turn(page, full)
        self.mode(page, "仅记忆")
        self.send_turn(page, memory)
        expect(messages).not_to_contain_text(full)

        def restore_hidden():
            expect(page.locator(DEMO)).to_have_count(0)
            page.reload()
            expect(page.locator(OTHER)).to_be_visible()
            expect(page.locator(DEMO)).to_have_count(0)
            page.locator("#search").fill("demo")
            page.locator(DEMO).click()
            expect(page.locator("#search")).to_have_value("")
            expect(page.locator(DEMO)).to_have_attribute("aria-current", "true")

        page.locator("#more").click()
        page.locator("#hide-chat").click()
        restore_hidden()
        self.mode(page, "完整角色")
        expect(messages).to_contain_text(full)
        expect(messages).not_to_contain_text(memory)
        expect(messages).not_to_contain_text(other)
        page.locator("#more").click()
        page.locator("#reset").click()
        page.locator("#approve-reset").click()
        self.expect_empty(messages)
        page.reload()
        page.locator(DEMO).click()
        self.mode(page, "完整角色")
        self.expect_empty(messages)
        self.mode(page, "仅记忆")
        expect(messages).to_contain_text(memory)
        self.configure(page)
        self.mode(page, "仅性格")
        self.send_turn(page, "仅性格的一条合成消息")
        self.mode(page, "完整角色")
        self.send_turn(page, "清空后的一条新消息")
        page.locator("#more").click()
        page.locator("#delete-chat").click()
        page.locator("#confirm-delete").click()
        restore_hidden()
        for label in ("完整角色", "仅记忆", "仅性格"):
            self.mode(page, label)
            self.expect_empty(messages)
        page.locator(OTHER).click()
        expect(messages).to_contain_text(other)
        self.assertEqual(self.complete.call_count, 5)
        self.assertEqual((self.base / "demo" / "memory.md").read_text("utf-8"), "五月游湖")
        self.assertEqual((self.base / "demo" / "persona.md").read_text("utf-8"), "喜欢用短句")

    def test_switch_contacts_approve_send_and_reset(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        messages = page.locator("#messages")
        editor = page.locator("#message")
        expect(editor).to_be_visible()
        expect(page.locator("#voice")).to_be_disabled()
        self.configure(page)

        for index, (contact, selected, excluded) in enumerate(
            ((OTHER, "六月爬山", "五月游湖"), (DEMO, "五月游湖", "六月爬山"))
        ):
            with self.subTest(contact=contact):
                page.locator(contact).click()
                expect(messages).not_to_contain_text(REPLY)
                text = f"第 {index + 1} 次合成对话"
                editor.fill(text)
                expect(editor).to_have_value(text)
                page.locator("#send").click()
                approve = page.locator("#approve-send")
                expect(approve).to_be_visible()
                # The preview may use /api/preview, never /api/chat or a provider.
                self.assertEqual(self.sent, [self.origin + "/api/chat"] * index)
                self.assertEqual(self.complete.call_count, index)
                approve.click()
                expect(messages).to_contain_text(REPLY)
                expect(messages).to_contain_text(text)
                self.assertEqual(self.complete.call_count, index + 1)
                call = self.complete.call_args.args[0]
                self.assertEqual(len(call), 2)
                self.assertIn(selected, call[0]["content"])
                self.assertNotIn(excluded, call[0]["content"])
                self.assertEqual(call[-1], {"role": "user", "content": text})

        page.locator("#more").click()
        page.locator("#reset").click()
        expect(messages).to_contain_text(REPLY)
        page.locator("#approve-reset").click()
        self.expect_empty(messages)
        self.assertEqual(self.sent, [self.origin + "/api/chat"] * 2)

    def test_narrow_contact_list_and_chat_have_no_horizontal_overflow(self):
        from playwright.sync_api import expect

        page = self.open_page(390, 844)
        fits = "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
        self.assertTrue(page.evaluate(fits))
        page.locator(DEMO).click()
        editor = page.locator("#message")
        expect(editor).to_be_visible()
        expect(page.locator("#voice")).to_be_disabled()
        editor.fill("尚未发送的测试文字" * 10)
        self.assertTrue(page.evaluate(fits))
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()

    def test_desktop_rail_switches_contacts_and_restores_search_without_sending(self):
        from playwright.sync_api import expect

        page = self.open_page(1100, 800)
        toggle = page.locator("#sidebar-toggle")
        search = page.locator("#search")
        editor = page.locator("#message")
        expect(toggle).to_have_attribute("aria-expanded", "true")
        page.locator(DEMO).click()
        editor.fill("未发送的草稿")
        search.fill("小蓝")
        with page.expect_response(self.origin + "/api/sidebar") as saved:
            toggle.click()
        self.assertTrue(saved.value.ok)
        expect(toggle).to_have_accessible_name("展开会话列表")
        expect(search).to_be_hidden()
        expect(page.locator("#contacts .address")).to_have_count(0)
        self.assertLess(page.locator("#sidebar").bounding_box()["width"], 90)
        expect(page.locator("#new")).to_be_visible()
        expect(page.locator("#settings")).to_have_accessible_name("设置")
        expect(page.locator(OTHER)).to_have_accessible_name("小绿")
        page.locator(OTHER + " .avatar").click()
        expect(page.locator("#name")).to_have_text("小绿")
        expect(page.locator("#dialog")).to_be_hidden()
        expect(editor).to_have_value("")
        page.locator(DEMO).click()
        expect(editor).to_have_value("未发送的草稿")
        page.reload()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        page.set_viewport_size({"width": 390, "height": 810})
        expect(toggle).to_be_hidden()
        expect(search).to_be_visible()
        page.locator(DEMO).click()
        page.locator("#back").click()
        expect(search).to_be_visible()
        page.set_viewport_size({"width": 1100, "height": 800})
        page.locator("#rail-search").click()
        expect(search).to_be_focused()
        expect(page.locator("#contacts .edit-avatar")).to_have_count(2)
        expect(toggle).to_have_attribute("aria-expanded", "true")
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()

    def test_sidebar_preserves_the_reading_position_and_bottom(self):
        page = self.open_page(850, 620)
        self.configure(page)
        page.locator(DEMO).click()
        for i in range(6):
            self.send_turn(page, str(i) + " 合成消息用于测试折叠后的文字换行。" * 6, first=i == 0)
        messages = page.locator("#messages")
        toggle = page.locator("#sidebar-toggle")
        toggle.click()
        gap = "(box) => box.scrollHeight - box.scrollTop - box.clientHeight"
        self.assertLessEqual(abs(messages.evaluate(gap)), 1)
        anchor = messages.locator(".line").nth(4)
        anchor.evaluate("(row) => row.scrollIntoView({block:'start'})")
        before = anchor.bounding_box()["y"]
        for _ in range(2):
            toggle.click()
            self.assertAlmostEqual(anchor.bounding_box()["y"], before, delta=2)
        self.assertEqual(self.complete.call_count, 6)

    def test_local_remark_search_cancel_reload_and_reset(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        editor = page.locator("#message")
        search = page.locator("#search")
        editor.fill("未发送的草稿")

        def edit():
            page.locator("#more").click()
            page.locator("#change-remark").click()
            return page.locator("#remark")

        edit().fill("不要保存")
        page.locator("#close").click()
        expect(page.locator("#name")).to_have_text("小蓝")
        edit().fill("夏天 🌿")
        page.locator("#remark-save").click()
        expect(page.locator("#name")).to_have_text("夏天 🌿")
        expect(editor).to_have_value("未发送的草稿")
        for term in ("小蓝", "夏天"):
            search.fill(term)
            expect(page.locator(DEMO)).to_contain_text("夏天 🌿")
            expect(page.locator(OTHER)).to_have_count(0)
        search.fill("")
        page.locator(OTHER).click()
        expect(page.locator("#name")).to_have_text("小绿")
        page.reload()
        expect(page.locator("#name")).to_have_text("夏天 🌿")
        field = edit()
        page.locator("#remark-reset").click()
        expect(field).to_have_value("")
        page.locator("#remark-save").click()
        expect(page.locator("#name")).to_have_text("小蓝")
        expect(page.locator(DEMO)).to_contain_text("小蓝")
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()

    def test_hide_search_restore_and_delete_threads(self):
        from playwright.sync_api import expect

        page = self.open_page(1200, 820)
        editor = page.locator("#message")
        search = page.locator("#search")
        name = page.locator("#name")
        editor.fill("不应丢失的草稿")
        page.locator(DEMO).click(button="right")
        page.locator("#toggle-chat").click()
        expect(page.locator(DEMO)).to_have_count(0)
        expect(page.locator("#idle")).to_be_visible()
        expect(page.locator("#messages")).to_be_hidden()
        search.fill("小蓝")
        expect(page.locator(DEMO)).to_contain_text("已隐藏")
        page.locator(DEMO).click()
        expect(editor).to_have_value("不应丢失的草稿")
        page.locator("#mode").click()
        page.locator(".choice").nth(1).click()
        editor.fill("第二个模式的草稿")
        page.locator("#more").click()
        page.locator("#delete-chat").click()
        page.locator("#cancel-delete").click()
        expect(editor).to_have_value("第二个模式的草稿")
        page.locator(DEMO).click(button="right")
        page.locator("#remove-chat").click()
        page.locator("#confirm-delete").click()
        expect(page.locator(DEMO)).to_have_count(0)
        expect(page.locator(OTHER)).to_be_visible()
        page.reload()
        expect(name).to_have_text("小绿")
        search.fill("小蓝")
        page.locator(DEMO).click()
        expect(name).to_have_text("小蓝")
        expect(editor).to_have_value("")
        expect(page.locator("#mode")).to_contain_text("完整角色")
        expect(page.locator(OTHER)).to_be_visible()
        self.complete.assert_not_called()

    def test_background_preview_cancel_switch_reload_and_reset(self):
        from io import BytesIO
        from playwright.sync_api import expect
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Background tests require Pillow")

        data = BytesIO()
        with Image.new("RGB", (700, 400), "navy") as sample:
            sample.save(data, format="PNG")
        picture = {"name": "lake.png", "mimeType": "image/png", "buffer": data.getvalue()}
        page = self.open_page(1200, 820)
        page.locator(DEMO).click()  # Keep the chat open when switching to a narrow viewport.
        wallpaper = page.locator("#wallpaper img")

        def edit():
            page.locator("#more").click()
            page.locator("#change-background").click()
            expect(page.locator("#background-file")).to_be_visible()

        for save in (False, True):
            edit()
            page.locator("#background-file").set_input_files(picture)
            expect(page.locator(".paper-preview img")).to_be_visible()
            expect(wallpaper).to_have_count(0)
            page.locator("#background-save" if save else "#close").click()
        expect(wallpaper).to_be_visible()
        notice = page.locator("#notice")
        expect(notice).to_contain_text("聊天背景已更新")
        for width in (1200, 390):
            with self.subTest(width=width):
                page.set_viewport_size({"width": width, "height": 820})
                expect(notice).to_be_visible()
                room = page.locator("#room").bounding_box()
                toast = notice.bounding_box()
                self.assertAlmostEqual(toast["x"] + toast["width"] / 2,
                                       room["x"] + room["width"] / 2, delta=1)
        page.set_viewport_size({"width": 1200, "height": 820})
        page.locator(OTHER).click()
        edit()
        expect(wallpaper).to_have_count(0)
        expect(page.locator("#background-reset")).to_be_hidden()
        page.locator("#close").click()
        page.reload()
        expect(wallpaper).to_be_visible()
        edit()
        page.locator("#background-reset").click()
        expect(wallpaper).to_be_visible()
        page.locator("#background-save").click()
        expect(wallpaper).to_have_count(0)
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()

    def test_avatar_crop_cancel_persistence_and_reset(self):
        from io import BytesIO
        from playwright.sync_api import expect
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Avatar tests require Pillow")

        data = BytesIO()
        with Image.new("RGB", (600, 300), "teal") as sample:
            sample.save(data, format="PNG")
        picture = {"name": "synthetic.png", "mimeType": "image/png", "buffer": data.getvalue()}
        page = self.open_page(1200, 820)
        for save in (False, True):
            page.locator("#portrait").click()
            page.locator("#avatar-file").set_input_files(picture)
            expect(page.locator(".crop canvas")).to_be_visible()
            page.locator("#zoom").press("ArrowRight")
            if save:
                page.locator("#avatar-save").click()
            else:
                page.locator("#close").click()
                expect(page.locator("#portrait img")).to_have_count(0)
        expect(page.locator("#portrait img")).to_be_visible()
        page.reload()
        expect(page.locator("#portrait img")).to_be_visible()
        page.locator(OTHER).click()
        expect(page.locator("#portrait img")).to_have_count(0)
        page.locator(DEMO).click()
        page.locator("#portrait").click()
        page.locator("#avatar-reset").click()
        page.locator("#avatar-confirm-reset").click()
        expect(page.locator("#portrait img")).to_have_count(0)
        expect(page.locator("#contacts .avatar img")).to_have_count(0)
        self.assertEqual(self.sent, [])
        self.complete.assert_not_called()
