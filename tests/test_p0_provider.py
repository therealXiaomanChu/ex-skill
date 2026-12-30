"""Offline protocol and disclosure checks. All connections are mocked."""

import http.client
import json
import socket
import ssl
import unittest
from unittest.mock import patch

from ex_skill import cli
from ex_skill.errors import ExSkillError
from ex_skill.provider import Provider


KEY = "synthetic-secret"
MESSAGES = [{"role": "user", "content": "周末去划船吗？🚣"}]
OFFICIAL = {
    "openai": ("https://api.openai.com/v1", "gpt-5.4-mini", "OPENAI_API_KEY"),
    "glm": ("https://open.bigmodel.cn/api/paas/v4", "glm-4.7-flash", "ZHIPUAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.8-flash",
               "GEMINI_API_KEY"),
    "mistral": ("https://api.mistral.ai/v1", "mistral-small-latest", "MISTRAL_API_KEY"),
}


def reply(text="好呀！", reason="stop"):
    return json.dumps({"choices": [{"message": {"content": text}, "finish_reason": reason}]},
                      ensure_ascii=False).encode()


class TestProvider(unittest.TestCase):
    def setUp(self):
        for protocol in ("HTTP", "HTTPS"):
            ctor = patch("ex_skill.provider.http.client." + protocol + "Connection")
            mocked = ctor.start()
            self.addCleanup(ctor.stop)
            response = mocked.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = reply()
            setattr(self, protocol.lower(), mocked)
        self.conn = self.https.return_value
        self.response = self.conn.getresponse.return_value.__enter__.return_value

    def test_presets_and_custom_endpoint(self):
        cases = [
            *((name, {}, url, model) for name, (url, model, _) in OFFICIAL.items()),
            ("deepseek", {}, "https://api.deepseek.com", "deepseek-v4-flash"),
            ("qwen", {}, "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
            ("custom", {"base_url": "https://demo.example/v1/", "model": "demo:1"},
             "https://demo.example/v1", "demo:1"),
            ("custom", {"base_url": "https://demo.example/v1/", "model": "openai"},
             "https://demo.example/v1", "openai"),
        ]
        for name, overrides, url, model in cases:
            with self.subTest(provider=name):
                client = Provider(name, **overrides, api_key=KEY, timeout=7)
                self.assertNotIn(KEY, repr(client))
                self.assertEqual((client.provider, client.base_url, client.model), (name, url, model))
                self.assertEqual(client.complete(MESSAGES), "好呀！")
                host, _, path = url.split("://")[1].partition("/")
                self.https.assert_called_with(host, None, timeout=7)
                args, kwargs = self.conn.request.call_args
                self.assertEqual(args, ("POST", ("/" + path if path else "") + "/chat/completions"))
                self.assertEqual(kwargs["headers"]["Authorization"], "Bearer " + KEY)
                self.assertEqual(json.loads(kwargs["body"].decode()),
                                 {"messages": MESSAGES, "model": model, "stream": False})
                self.assertNotIn(KEY.encode(), kwargs["body"])
                self.conn.close.assert_called()

    def test_official_addresses_are_bound_to_the_preset(self):
        for name, (url, model, _) in OFFICIAL.items():
            host, _, path = url.removeprefix("https://").partition("/")
            for valid in (url + "/", f"https://{host}:443/{path}"):
                with self.subTest(name=name, valid=valid):
                    self.assertEqual(Provider(name, base_url=valid, api_key=KEY).model, model)
            for bad in (f"https://{host}.example/{path}", f"https://{host}:9999/{path}",
                        f"http://{host}/{path}", url + "/extra", "https://api.deepseek.com"):
                with self.subTest(name=name, bad=bad), self.assertRaises(ExSkillError):
                    Provider(name, base_url=bad, api_key=KEY)
        self.https.assert_not_called()
        self.http.assert_not_called()

    def test_cli_uses_the_selected_providers_own_env_var(self):
        for name, (url, model, env) in OFFICIAL.items():
            args = cli._parser().parse_args(["chat", "demo", "--provider", name])
            with self.subTest(name=name), patch.object(cli, "os") as system:
                system.environ = {env: KEY}
                client = cli._provider(args)
                self.assertEqual((client.base_url, client.model, client._key), (url, model, KEY))
        self.https.assert_not_called()

    def test_mistyped_key_and_console_address_are_local_errors(self):
        for data, text in [
            (dict(provider="custom", model="openai", api_key=KEY,
                  base_url="https://platform.openai.com/api-keys"), "管理网页"),
            (dict(provider="openai", model="OpenAI", api_key=KEY), "模型 ID"),
            (dict(provider="openai", api_key="https://example.com/" + KEY), "API Key 栏"),
        ]:
            with self.assertRaisesRegex(ExSkillError, text) as exc:
                Provider(**data)
            self.assertNotIn(KEY, str(exc.exception))
        self.https.assert_not_called()
        self.http.assert_not_called()

    def test_qwen_dedicated_workspace(self):
        host = "ws-test.cn-beijing.maas.aliyuncs.com"
        url = f"https://{host}/compatible-mode/v1"
        Provider("qwen", base_url=url, api_key=KEY).complete(MESSAGES)
        self.https.assert_called_once_with(host, None, timeout=60)

    def test_ollama_never_forwards_a_secret(self):
        local = Provider("ollama", api_key=KEY)
        self.assertEqual(local.model, "qwen3:8b")
        self.assertEqual(local.complete(MESSAGES), "好呀！")
        self.http.assert_called_once_with("127.0.0.1", 11434, timeout=60)
        args, kwargs = self.http.return_value.request.call_args
        self.assertEqual(args, ("POST", "/v1/chat/completions"))
        self.assertNotIn("Authorization", kwargs["headers"])

    def test_custom_local_can_omit_key(self):
        for host in ("127.0.0.1", "localhost", "[::1]"):
            client = Provider("custom", base_url=f"http://{host}:1234/v1", model="demo")
            self.assertEqual(client.complete(MESSAGES), "好呀！")
            self.assertNotIn("Authorization", self.http.return_value.request.call_args.kwargs["headers"])

    def test_configuration_fails_before_connecting(self):
        for name, overrides in [
            ("missing", {}), ("custom", {}), ("custom", {"model": "demo"}),
            ("custom", {"base_url": "https://demo.example/v1", "model": "demo"}),
            ("qwen", {}), ("deepseek", {}), ("deepseek", {"api_key": "x\r\nX-Injected: yes"}),
            ("ollama", {"timeout": 0}), ("ollama", {"timeout": float("nan")}),
        ]:
            with self.subTest(name=name, overrides=overrides), self.assertRaises(ExSkillError):
                Provider(name, **overrides)
        self.https.assert_not_called()
        self.http.assert_not_called()

    def test_do_not_misdirect_credentials(self):
        for name, url in [
            ("deepseek", "https://api.deepseek.com.other.example"),
            ("deepseek", "https://api.deepseek.com:4444"),
            ("deepseek", "http://localhost:11434/v1"),
            ("qwen", "https://other.example/compatible-mode/v1"),
            ("qwen", "https://ws.cn-beijing.maas.aliyuncs.com.other.example/compatible-mode/v1"),
            ("ollama", "https://remote.example/v1"),
            ("custom", "https://user:synthetic-secret@demo.example/v1"),
            ("custom", "https://demo.example/v1?apikey=synthetic-secret"),
            ("custom", "https://demo.example/v1#synthetic-secret"),
            ("custom", "http://localhost.other.example/v1"),
            ("custom", "http://[::1]other.example/v1"),
            ("custom", "http://localhost:999999/v1"),
            ("custom", "file:///test"), ("custom", "https://demo.example\n/"),
        ]:
            with self.subTest(name=name, url=url), self.assertRaises(ExSkillError) as exc:
                Provider(name, model="demo", base_url=url, api_key=KEY)
            self.assertNotIn(KEY, str(exc.exception))
        self.https.assert_not_called()
        self.http.assert_not_called()

    def test_only_text_messages_reach_transport(self):
        for messages in ([], [{"role": "user", "content": "ok", "raw_text": "other user"}],
                         [{"role": "tool", "content": "command"}],
                         [{"role": "user", "content": "\ud800"}]):
            with self.assertRaises(ExSkillError):
                Provider("deepseek", api_key=KEY).complete(messages)
        self.https.assert_not_called()

    def test_reject_malformed_empty_truncated_or_oversized_answer(self):
        for payload in (b"{}", b"\xff", b'{"choices":[]}', reply(None), reply("  "),
                        reply("partial", "length"), reply(KEY, "tool_calls"),
                        b"a" * (2 * 1024 * 1024 + 1)):
            self.response.read.return_value = payload
            with self.assertRaises(ExSkillError) as exc:
                Provider("deepseek", api_key=KEY).complete(MESSAGES)
            self.assertNotIn(KEY, str(exc.exception))
        self.response.read.assert_called_with(2 * 1024 * 1024 + 1)

    def test_never_retries_or_reads_error_body_or_redirects(self):
        self.response.read.return_value = KEY.encode()
        for status in (302, 307, 400, 401, 403, 404, 429, 500):
            self.response.status = status
            self.conn.request.reset_mock()
            with self.assertRaises(ExSkillError) as exc:
                Provider("deepseek", api_key=KEY).complete(MESSAGES)
            self.assertNotIn(KEY, str(exc.exception))
            self.conn.request.assert_called_once()
        self.response.read.assert_not_called()

    def test_network_failures_hide_sensitive_details(self):
        for error in (socket.timeout, ssl.SSLError, OSError, http.client.BadStatusLine):
            self.conn.request.side_effect = error(KEY + MESSAGES[0]["content"])
            with self.assertRaises(ExSkillError) as exc:
                Provider("deepseek", api_key=KEY).complete(MESSAGES)
            self.assertNotIn(KEY, str(exc.exception))
            self.assertNotIn(MESSAGES[0]["content"], str(exc.exception))
            self.conn.close.assert_called()
