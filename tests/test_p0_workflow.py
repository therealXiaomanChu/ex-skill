"""Consent boundaries and wire-level tests. All messages and credentials are synthetic."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import Mock, patch

from ex_skill.cli import main
from ex_skill.__main__ import _internal_writer
from ex_skill.core import Creation, Conversation, HISTORY_PAIRS, parse_draft
from ex_skill.errors import ExSkillError


ROOT = Path(__file__).resolve().parents[1]
ANSWER = json.dumps({"memory": "周日去了书店", "persona": "喜欢短句"})
PROFILE = {"slug": "demo", "name": "小蓝", "memory": "旧相册",
           "persona": "嗯呢", "meta": {"secret": "PRIVATE"}, "skill": "RAW SKILL"}


class WorkflowTests(unittest.TestCase):
    def test_separate_approval_for_generation_and_save(self):
        request = Creation("小蓝", "周日逛书店")
        llm, store = Mock(), Mock()
        llm.complete.return_value = ANSWER
        for value in (False, None, "false", 1):
            with self.assertRaises(ExSkillError):
                request.generate(llm, confirmed=value)
        llm.complete.assert_not_called()
        draft = request.generate(llm, confirmed=True)
        messages, = llm.complete.call_args.args
        self.assertIn("关系概览", messages[0]["content"])
        self.assertIn("Layer 2", messages[0]["content"])
        self.assertEqual(messages[1], {"role": "user", "content": request.preview()})
        with self.assertRaises(ExSkillError):
            draft.save(store, "demo", "小蓝")
        store.create.assert_not_called()
        draft.save(store, "demo", "小蓝", confirmed=True)
        store.create.assert_called_once_with("demo", "小蓝", "周日去了书店", "喜欢短句")

    def test_no_untrusted_paths_or_incomplete_drafts(self):
        self.assertEqual(parse_draft("```json\n" + ANSWER + "\n```"), parse_draft(ANSWER))
        for doc in ("", "not JSON", "[]", "null", '{"memory":"x"}',
                    '{"memory":"x","persona":" "}', '{"memory":"x","persona":{}}',
                    '{"memory":"x","persona":"p","slug":"../other"}',
                    '{"memory":"x","persona":"\\ud800"}'):
            with self.subTest(doc=doc), self.assertRaises(ExSkillError):
                parse_draft(doc)

    def test_chat_only_sends_the_confirmed_fields(self):
        for mode, keys in [("full", {"memory", "persona"}), ("memory", {"memory"}),
                           ("persona", {"persona"})]:
            bot = Conversation(PROFILE, mode)
            provider = Mock()
            provider.complete.return_value = "嗯"
            with self.assertRaises(ExSkillError):
                bot.reply(provider, "你好")
            provider.complete.assert_not_called()
            bot.reply(provider, "你好", confirmed=True)
            self.assertEqual(set(json.loads(bot.preview)), keys | {"name"})
            system = provider.complete.call_args.args[0][0]["content"]
            self.assertIn(bot.preview, system)
            self.assertNotIn("PRIVATE", system)
            self.assertNotIn("RAW SKILL", system)
            for key in {"memory", "persona"} - keys:
                self.assertNotIn(PROFILE[key], system)

    def test_incomplete_old_profile_safely_uses_available_mode(self):
        archive = dict(PROFILE, persona="")
        with self.assertRaises(ExSkillError):
            Conversation(archive)
        self.assertIn("旧相册", Conversation(archive, "memory").preview)

    def test_history_is_bounded_local_and_resettable(self):
        bot, fake = Conversation(PROFILE), Mock()
        fake.complete.side_effect = [ExSkillError("超时")] + ["好"] * (HISTORY_PAIRS + 3)
        with self.assertRaises(ExSkillError):
            bot.reply(fake, "failed", confirmed=True)
        for i in range(HISTORY_PAIRS + 2):
            bot.reply(fake, str(i), confirmed=True)
        messages = fake.complete.call_args.args[0]
        self.assertNotIn("failed", repr(messages))
        self.assertEqual(len(messages), 2 * HISTORY_PAIRS + 2)
        self.assertEqual(messages[1]["content"], "1")
        bot.reset()
        bot.reply(fake, "new", confirmed=True)
        self.assertEqual(len(fake.complete.call_args.args[0]), 2)


class TerminalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="项目 测试 ")
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.base = self.project / "exes"
        self.source = self.project / "私有 样本.csv"
        self.source.write_bytes(("StrTalker,IsSender,StrContent\n小蓝,0,去书店吧\n"
                                 "小蓝鲸,0,不应出现\n小蓝,1,也不应出现\n").encode())
        self.create = ["create", "demo", "--name", "小蓝", "--file", str(self.source),
                       "--source", "wechat", "--target", "小蓝"]

    def invoke(self, args, answers, completion):
        out = io.StringIO()
        with patch("builtins.input", side_effect=answers), redirect_stdout(out), redirect_stderr(out), \
                patch.dict(os.environ, {"DEEPSEEK_API_KEY": "example-only"}, clear=True), \
                patch("ex_skill.provider.Provider.complete", side_effect=completion) as send:
            code = main(["--base-dir", str(self.base), *args])
        self.assertNotIn("example-only", out.getvalue())
        return code, out.getvalue(), send

    def test_embedded_dispatch_only_uses_legacy_writer_in_staging(self):
        self.assertEqual(_internal_writer(["combine", str(self.project), "test"]), 2)
        self.assertEqual(_internal_writer(["delete", str(self.project), "test"]), 2)
        stage = self.project / ".ex-skill-test"
        folder = stage / "demo"
        folder.mkdir(parents=True)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(_internal_writer(["init", str(stage), "demo"]), 0)
            (folder / "meta.json").write_text('{"name": "测试"}', encoding="utf-8")
            (folder / "memory.md").write_text("一起去书店", encoding="utf-8")
            (folder / "persona.md").write_text("喜欢短句", encoding="utf-8")
            self.assertEqual(_internal_writer(["combine", str(stage), "demo"]), 0)
        content = (folder / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("一起去书店", content)
        self.assertIn("喜欢短句", content)

    def test_global_install_ignores_unrelated_tools_package(self):
        unrelated = self.project / "tools"
        unrelated.mkdir()
        (unrelated / "__init__.py").write_text("raise RuntimeError('wrong tools')", encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(self.project), PYTHONIOENCODING="utf-8")
        result = subprocess.run(
            [sys.executable, "-B", "-S", "-X", "utf8", str(ROOT / "ex_skill"), *self.create, "--preview"],
            cwd=self.project, env=env, capture_output=True, encoding="utf-8", timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("去书店吧", result.stdout)
        self.assertFalse(self.base.exists())

    def test_preview_and_cancel_create_nothing(self):
        for flags, answers in ((["--preview"], []), (["--provider", "deepseek"], ["n"])):
            code, text, send = self.invoke(self.create + flags, answers, [])
            self.assertEqual(code, 0)
            self.assertIn("去书店吧", text)
            self.assertNotIn("不应出现", text)
            self.assertNotIn(self.source.name, text)
            send.assert_not_called()
            self.assertFalse(self.base.exists())

    def test_refuse_unfiltered_notes_with_target(self):
        args = ["create", "blue", "--file", str(self.source), "--target", "小蓝", "--preview"]
        code, text, send = self.invoke(args, [], [])
        self.assertEqual(code, 1)
        self.assertNotIn("不应出现", text)
        send.assert_not_called()

    def test_cancel_save_timeout_invalid_draft_and_eof(self):
        for answers, response, expected in [
            (["y", "n"], [ANSWER], 0), (["y"], [ExSkillError("超时")], 1),
            (["y"], ["invalid"], 1), (["y", EOFError()], [ANSWER], 130),
        ]:
            code, _, send = self.invoke(self.create + ["--provider", "deepseek"], answers, response)
            self.assertEqual(code, expected)
            self.assertEqual(send.call_count, 1)
            self.assertFalse(self.base.exists())

    def test_cli_wire_round_trip_from_another_project(self):
        calls = []

        class FakeAPI(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append((self.path, body))
                content = ANSWER if len(calls) == 1 else "周日见。"
                payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

        server = HTTPServer(("127.0.0.1", 0), FakeAPI)
        self.addCleanup(server.server_close)
        worker = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)

        flags = ["--provider", "custom", "--base-url",
                 f"http://127.0.0.1:{server.server_port}/v1", "--model", "mock-only"]

        def cmd(args, inputs=""):
            env = dict(os.environ, EX_SKILL_API_KEY="", PYTHONIOENCODING="utf-8")
            result = subprocess.run(
                [sys.executable, "-B", "-S", "-X", "utf8", str(ROOT / "ex_skill"), *args],
                cwd=self.project, env=env, input=inputs, capture_output=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        cmd(self.create + flags, "y\ny\n")
        self.assertIn("小蓝", cmd(["list", "--base-dir", str(self.base)]))
        self.assertEqual(calls[0][0], "/v1/chat/completions")
        request = calls[0][1]["messages"][1]["content"]
        self.assertEqual(json.loads(request), {"name": "小蓝", "material": "去书店吧"})
        self.assertNotIn("不应出现", repr(calls))
        folder = self.base / "demo"
        snapshot = {p: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        self.assertEqual({p.name for p in snapshot}, {"memory.md", "persona.md", "SKILL.md", "meta.json"})
        cmd(["chat", "demo", *flags], "n\n")
        self.assertEqual(len(calls), 1)
        out = cmd(["chat", "demo", *flags], "y\n周几？\n再说一遍\n/reset\n你好\n/quit\n")
        self.assertIn("周日见。", out)
        self.assertEqual([len(body["messages"]) for _, body in calls], [2, 2, 4, 2])
        self.assertEqual(snapshot, {p: p.read_bytes() for p in folder.iterdir() if p.is_file()})
