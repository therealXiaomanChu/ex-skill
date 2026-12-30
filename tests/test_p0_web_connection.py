"""Run the local Web routes against a real, loopback-only Chat Completions socket."""

from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

from ex_skill.provider import Provider
from tests.test_p0_web_settings import FakeVault

HAS_WEB = find_spec("fastapi") and find_spec("httpx")
if HAS_WEB:
    from httpx import ASGITransport, AsyncClient
    from ex_skill.web_server import create_server


KEY = "synthetic-loopback-secret"
PRIVATE = "仅供模拟的私人资料"
ORIGIN = "http://127.0.0.1:63210"


class ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        model = self.server
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model.calls.append((self.path, self.headers.get("Authorization"), body))
        if model.status == "timeout":
            model.release.wait(3)
            return
        data = {"choices": [{"message": {"content": model.reply}, "finish_reason": "stop"}]}
        if model.status != 200:
            data = {"error": {"message": KEY + PRIVATE}}
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(model.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@unittest.skipUnless(HAS_WEB, "Optional FastAPI and httpx dependencies unavailable")
class WebConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        vault = patch("ex_skill.web_settings._vault", return_value=FakeVault())
        self.vault = vault.start()
        self.addCleanup(vault.stop)
        app = create_server(self.base, "demo-token", 63210)
        self.client = AsyncClient(transport=ASGITransport(app=app), base_url=ORIGIN,
                                  headers={"Origin": ORIGIN, "X-Ex-Skill": "demo-token"})
        self.addAsyncCleanup(self.client.aclose)

        server = self.model = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        self.addCleanup(server.server_close)
        server.calls, server.release = [], Event()
        server.status, server.reply = 200, KEY + PRIVATE
        worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.release.set)
        self.url = f"http://127.0.0.1:{server.server_port}/local/v1"
        self.config = dict(provider="custom", model="demo", base_url=self.url + "/", api_key=KEY)

    async def post(self, action, status=200, **payload):
        response = await self.client.post("/api/" + action, json=payload)
        self.assertNotIn(KEY, response.text)
        self.assertEqual(response.status_code, status, response.text)
        result = response.json()
        if status != 200:
            self.assertEqual(set(result), {"error"})
            self.assertNotIn(PRIVATE, result["error"])
        return result

    def messages(self, index, key=KEY):
        path, auth, body = self.model.calls[index]
        self.assertEqual(path, "/local/v1/chat/completions")
        self.assertEqual(auth, "Bearer " + key if key else None)
        self.assertEqual(body["model"], "demo")
        self.assertIs(body["stream"], False)
        self.assertNotIn(KEY, json.dumps(body))
        return body["messages"]

    async def test_probe_save_generate_and_chat(self):
        await self.post("test-connection", 400, config=self.config)
        self.assertFalse(self.model.calls)
        result = await self.post("test-connection", confirmed=True, config=self.config, message=PRIVATE)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(self.messages(0), [{"role": "user", "content": "Reply with OK."}])
        self.assertIsNone((await self.post("settings"))["config"])
        saved = await self.post("save-settings", confirmed=True, config=self.config, remember=False)
        self.assertEqual(saved, await self.post("settings"))
        self.assertEqual(saved["config"], dict(provider="custom", model="demo",
                                              base_url=self.url, remembered=False))
        self.assertEqual(len(self.model.calls), 1)

        profile = dict(slug="lake", name="小蓝", confirmed=True)
        fields = dict(memory="一起看日落", persona="喜欢短句")
        self.model.reply = json.dumps(fields, ensure_ascii=False)
        draft = await self.post("generate", **profile, material=PRIVATE, config=self.config)
        self.assertEqual(draft, fields)
        self.assertEqual(json.loads(self.messages(1)[-1]["content"]), dict(name="小蓝", material=PRIVATE))
        await self.post("save", **profile, **draft)
        target = dict(slug="lake", mode="full")
        preview = await self.post("preview", **target)
        self.assertEqual(len(self.model.calls), 2)
        self.model.reply = "好呀"
        reply = await self.post("chat", **target, confirmed=True, revision=preview["revision"],
                                config=self.config, message="去看日落吗")
        self.assertEqual(reply, {"reply": "好呀"})
        self.assertEqual(len(self.model.calls), 3)
        system, message = self.messages(2)
        self.assertIn(preview["preview"], system["content"])
        self.assertEqual(message, {"role": "user", "content": "去看日落吗"})
        self.vault.assert_not_called()
        for path in self.base.rglob("*"):
            if path.is_file():
                self.assertNotIn(KEY.encode(), path.read_bytes())

    async def test_only_saved_address_can_use_remembered_secret(self):
        saved = await self.post("save-settings", confirmed=True, config=self.config, remember=True)
        public = saved["config"]
        self.assertTrue(public["remembered"])
        modified = dict(public, base_url=self.url + "/other")
        await self.post("test-connection", 400, confirmed=True, config=modified)
        self.assertFalse(self.model.calls)
        await self.post("test-connection", confirmed=True, config=public)
        self.messages(0)
        await self.post("forget-settings", confirmed=True)
        await self.post("test-connection", 400, confirmed=True, config=public)
        await self.post("test-connection", confirmed=True, config=dict(public, remembered=False))
        self.messages(1, key=None)
        self.assertEqual(len(self.model.calls), 2)

    async def test_auth_and_timeout_errors_are_private_and_not_retried(self):
        for index, (status, expected) in enumerate(((401, "认证"), ("timeout", "超时"))):
            with self.subTest(status=status):
                self.model.status = status
                # Only shorten the deadline. Use the real client and socket in both cases.
                with patch("ex_skill.web_settings.Provider", partial(Provider, timeout=0.3)):
                    result = await self.post("test-connection", 400, confirmed=True, config=self.config)
                self.assertIn(expected, result["error"])
                self.assertEqual(len(self.model.calls), index + 1)
                self.messages(index)
        self.assertIsNone((await self.post("settings"))["config"])
