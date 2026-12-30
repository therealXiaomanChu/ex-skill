"""Loopback web boundary checks. The original Skill needs no web dependencies."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import unittest
from unittest.mock import patch

try:
    import fastapi
    import httpx
    import uvicorn
except ImportError:
    HAS_WEB = False
else:
    HAS_WEB = True
    from ex_skill import web_server
    from ex_skill.errors import ExSkillError


ORIGIN = "http://127.0.0.1:63210"
TOKEN = "demo-ticket"
HEADERS = {"Origin": ORIGIN, "X-Ex-Skill": TOKEN}


@unittest.skipUnless(HAS_WEB, "optional FastAPI, uvicorn and httpx")
class TestWebServer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        api = fastapi.APIRouter()
        self.calls = []

        @api.post("/api/echo")
        def echo(payload: dict):
            self.calls.append(payload)
            return payload

        @api.post("/api/fail")
        def fail():
            raise OSError("private-token-and-chat")

        router = patch.object(web_server, "router_for", return_value=api)
        router.start()
        self.addCleanup(router.stop)
        transport = httpx.ASGITransport(app=web_server.create_server("unused", TOKEN, 63210))
        self.client = httpx.AsyncClient(transport=transport, base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    async def test_only_bundled_assets_and_no_public_docs(self):
        with patch.object(Path, "read_text", return_value='<meta content="__EX_SKILL_TOKEN__">'):
            for path in ("/", "/index.html"):
                response = await self.client.get(path)
                self.assertEqual(response.text, f'<meta content="{TOKEN}">')
                self.assertEqual(response.headers["cache-control"], "no-store")
                csp = response.headers["content-security-policy"]
                self.assertIn("script-src 'self'", csp)
                self.assertIn("connect-src 'self'", csp)
                self.assertIn("frame-ancestors 'none'", csp)
        with patch.object(Path, "read_bytes", return_value=b"test"):
            for path in ("/style.css", "/app.js"):
                self.assertEqual((await self.client.get(path)).content, b"test")
        for path in ("/docs", "/redoc", "/openapi.json", "/exes/u/meta.json", "/web_server.py"):
            self.assertEqual((await self.client.get(path)).status_code, 404)

    async def test_host_is_exact_even_for_html(self):
        for host in ("localhost:63210", "127.0.0.1", "127.0.0.1:63211", "other.example:63210"):
            response = await self.client.get("/", headers={"Host": host})
            self.assertEqual(response.status_code, 403)
            self.assertNotIn(TOKEN, response.text)

    async def test_same_origin_request_passes_with_json_charset(self):
        headers = dict(HEADERS, **{"Content-Type": "application/json; charset=utf-8"})
        response = await self.client.post("/api/echo", headers=headers, json={"test": "中文🌷"})
        self.assertEqual(response.json(), {"test": "中文🌷"})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("access-control-allow-origin", response.headers)

    async def test_denies_wrong_origin_method_type_or_token(self):
        for headers in ({}, {"Origin": ORIGIN}, {"X-Ex-Skill": TOKEN},
                        dict(HEADERS, Origin="https://other.example"),
                        dict(HEADERS, **{"X-Ex-Skill": "wrong"})):
            response = await self.client.post("/api/echo", json={}, headers=headers)
            self.assertEqual(response.status_code, 403)
            self.assertIn("error", response.json())
        wrong_method = await self.client.get("/api/echo", headers=HEADERS)
        wrong_type = await self.client.post("/api/echo", headers=HEADERS, content="{}")
        self.assertEqual(wrong_method.status_code, 405)
        self.assertEqual(wrong_type.status_code, 415)
        self.assertFalse(self.calls)

    async def test_rejects_oversized_and_chunked_before_dispatch(self):
        headers = {**HEADERS, "Content-Type": "application/json"}
        declared = {**headers, "Content-Length": str(12 * 1024 * 1024 + 1)}
        response = await self.client.post("/api/echo", headers=declared, content=b"{}")
        self.assertEqual(response.status_code, 413)
        with patch.object(web_server, "_LIMIT", 5):
            async def chunks():
                yield b'{"a"'
                yield b':1}'
            response = await self.client.post("/api/echo", headers=headers, content=chunks())
            self.assertEqual(response.status_code, 413)
        self.assertFalse(self.calls)

    async def test_invalid_json_and_internal_errors_never_echo_input(self):
        for path, status in (("/api/echo", 422), ("/api/fail", 500)):
            response = await self.client.post(path, headers=HEADERS, json="private-token-and-chat")
            self.assertEqual(response.status_code, status)
            self.assertNotIn("private-token-and-chat", response.text)
            self.assertIn("error", response.json())
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_launch_binds_only_loopback_and_omits_secrets(self):
        console = io.StringIO()
        secret = patch.object(web_server.secrets, "token_urlsafe", return_value=TOKEN)
        no_thread = patch.object(web_server.threading, "Thread")
        with patch.object(uvicorn, "Server") as server, secret, no_thread as thread, redirect_stdout(console):
            web_server.launch("unused", open_browser=False)
            thread.assert_not_called()
            config = server.call_args.args[0]
            self.assertFalse(config.access_log)
            self.assertFalse(config.proxy_headers)
            self.assertEqual(config.host, "127.0.0.1")
            self.assertGreater(config.port, 0)
            self.assertIn(f"http://127.0.0.1:{config.port}/", console.getvalue())
            self.assertNotIn(TOKEN, console.getvalue())
            server.return_value.run.assert_called_once()
        for port in (-1, 65536):
            with self.assertRaises(ExSkillError):
                web_server.launch("unused", port=port)
