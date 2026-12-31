"""Loopback-only entry point. Import this module only for the optional web UI."""

import html
from pathlib import Path
import secrets
import socket
import threading
import webbrowser

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException

from .errors import ExSkillError
from .storage import Store
from .web_i18n import translate
from .web_settings import request_locale, ui_language


_HOST = "127.0.0.1"
_STATIC = Path(__file__).resolve().parent / "static"
_LIMIT = 12 * 1024 * 1024
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


def router_for(base_dir):
    from .web_api import router_for as factory

    return factory(base_dir)


def _error(request, status, text):
    return JSONResponse({"error": translate(text, request_locale(request))}, status_code=status)


class _LocalOnly:
    """Check the browser boundary before handing a bounded request to FastAPI."""

    def __init__(self, app, host, token):
        self.app = app
        self.host = host
        self.token = token.encode("ascii")

    def _check(self, request):
        headers = request.headers
        if headers.getlist("host") != [self.host]:
            return _error(request, 403, "仅允许通过本机启动地址访问。")
        path = request.scope["path"]
        if not (path == "/api" or path.startswith("/api/")):
            if path not in ("/", "/index.html", "/app.js", "/i18n.js", "/style.css"):
                return _error(request, 404, "找不到该资源。")
            if request.method != "GET":
                return _error(request, 405, "仅支持 GET。")
            return None
        if request.method != "POST":
            return _error(request, 405, "仅支持 POST。")
        keys = headers.getlist("x-ex-skill")
        if (headers.getlist("origin") != ["http://" + self.host] or len(keys) != 1
                or not secrets.compare_digest(keys[0].encode("latin-1"), self.token)):
            return _error(request, 403, "页面授权已失效，请在本机刷新页面。")
        types = headers.getlist("content-type")
        if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
            return _error(request, 415, "请使用 JSON 请求。")
        return None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        started = False

        async def protected_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(_HEADERS)
                started = True
            await send(message)

        try:
            request = Request(scope, receive)
            denial = self._check(request)
            if denial is not None:
                return await denial(scope, receive, protected_send)

            # Content-Length can be absent for streamed requests. Enforce the
            # bound while reading and before invoking any business logic.
            lengths = request.headers.getlist("content-length")
            if lengths and (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()):
                return await _error(request, 400, "请求长度无效。")(scope, receive, protected_send)
            if lengths and (len(lengths[0]) > 10 or int(lengths[0]) > _LIMIT):
                return await _error(request, 413, "请求超过 12 MiB。")(scope, receive, protected_send)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > _LIMIT:
                    return await _error(request, 413, "请求超过 12 MiB。")(scope, receive, protected_send)
                body.extend(chunk)

            async def replay():
                nonlocal body
                if body is None:
                    return await receive()
                data, body = bytes(body), None
                return {"type": "http.request", "body": data, "more_body": False}

            await self.app(scope, replay, protected_send)
        except Exception:
            # Do not expose a request body, key, path or stack trace in responses or logs.
            if not started:
                await _error(request, 500, "本地服务处理失败。")(scope, receive, protected_send)


def create_server(base_dir, token, port) -> FastAPI:
    if not token or not token.isascii() or not token.isprintable():
        raise ExSkillError("页面授权配置无效。")
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)
    app.add_middleware(_LocalOnly, host=f"{_HOST}:{port}", token=token)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return _error(request, 422, "请求格式错误，请核对输入。")

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return _error(request, exc.status_code, "本地请求无效。")

    @app.exception_handler(ExSkillError)
    async def known_error(request, exc):
        return _error(request, 400, str(exc))

    @app.get("/")
    @app.get("/index.html")
    def index():
        page = (_STATIC / "index.html").read_text(encoding="utf-8")
        page = page.replace("__EX_UI_LANGUAGE__", ui_language(Store(base_dir)))
        return Response(page.replace("__EX_SKILL_TOKEN__", html.escape(token)), media_type="text/html")

    @app.get("/style.css")
    def css():
        return Response((_STATIC / "style.css").read_bytes(), media_type="text/css")

    @app.get("/i18n.js")
    def translations():
        return Response((_STATIC / "i18n.js").read_bytes(), media_type="text/javascript")

    @app.get("/app.js")
    def javascript():
        return Response((_STATIC / "app.js").read_bytes(), media_type="text/javascript")

    app.include_router(router_for(base_dir))
    return app


def _open(url):
    try:
        webbrowser.open(url)
    except (webbrowser.Error, OSError):
        print("无法自动打开浏览器，请手动访问上方地址。")


def launch(base_dir, port=0, open_browser=True):
    import uvicorn

    if type(port) is not int or not 0 <= port <= 65535:
        raise ExSkillError("端口必须是 0 至 65535 的整数。")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((_HOST, port))
            sock.listen(128)
        except OSError:
            raise ExSkillError("无法监听本机端口，请选择其他端口。") from None
        port = sock.getsockname()[1]
        app = create_server(base_dir, secrets.token_urlsafe(32), port)
        config = uvicorn.Config(app, host=_HOST, port=port, proxy_headers=False, ws="none",
                                access_log=False, server_header=False, log_level="critical")
        url = f"http://{_HOST}:{port}/"
        print(f"ex-skill 正在本机运行  {url}   按 Ctrl+C 退出。", flush=True)
        if open_browser:
            threading.Thread(target=_open, args=(url,), daemon=True).start()
        uvicorn.Server(config).run(sockets=[sock])
