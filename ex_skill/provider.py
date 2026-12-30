"""Small, non-streaming Chat Completions client for the standalone application."""

import http.client
import json
import re
import socket
import ssl
from urllib.parse import urlsplit

from .errors import ExSkillError


_DEFAULTS = {
    "openai": ("https://api.openai.com/v1", "gpt-5.4-mini"),
    "deepseek": ("https://api.deepseek.com", "deepseek-v4-flash"),
    "qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    "glm": ("https://open.bigmodel.cn/api/paas/v4", "glm-4.7-flash"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.8-flash"),
    "mistral": ("https://api.mistral.ai/v1", "mistral-small-latest"),
    "ollama": ("http://127.0.0.1:11434/v1", "qwen3:8b"),
    "custom": ("", ""),
}
_WORKSPACE = re.compile(
    r"[a-z0-9-]+\.(?:cn-beijing|us-east-1|ap-southeast-1|ap-northeast-1)\.maas\.aliyuncs\.com"
)
_LOCAL = {"localhost", "127.0.0.1", "::1"}
_MAX_RESPONSE = 2 * 1024 * 1024
_HTTP_ERRORS = {
    400: "模型请求格式或上下文长度不受支持。",
    401: "模型认证失败，请检查 API Key 和服务地域。",
    402: "模型账户余额不足。",
    403: "无权使用该模型，请检查权限和服务地域。",
    404: "模型或接口不存在，请检查模型名和服务地址。",
    413: "请求过大，请缩短输入。",
    429: "模型服务限流或额度不足，请稍后再试。",
}


def _endpoint(provider, url, *, for_display=False):
    # Parse once and use the very same host/port for the socket. Reject ambiguous
    # authority syntax, query-string credentials and invisible control characters.
    invalid = "请填写不含凭据、查询参数或片段的完整模型服务地址。"
    if not url or not url.isascii() or re.search(r"[\x00-\x20\x7f@?#\\]", url):
        raise ExSkillError(invalid)
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ExSkillError(invalid) from None
    if not host or parts.scheme not in ("http", "https") or port == 0:
        raise ExSkillError(invalid)
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    if authority != parts.netloc.lower() or "%" in host:
        raise ExSkillError(invalid)
    if not for_display and host.rstrip(".") == "platform.openai.com":
        raise ExSkillError("服务地址填成了 OpenAI 管理网页。请选择 OpenAI 官方，或填写 https://api.openai.com/v1。")
    if parts.scheme != "https" and host not in _LOCAL:
        raise ExSkillError("远程模型服务必须使用 HTTPS。")
    if provider == "ollama" and host not in _LOCAL:
        raise ExSkillError("Ollama 预设仅允许本机服务。")

    # A preset's secret must never be forwarded to an arbitrary override URL.
    if provider not in ("ollama", "custom"):
        if provider == "deepseek":
            trusted = host == "api.deepseek.com" and parts.path in ("", "/v1")
        elif provider == "qwen":
            trusted = (host == "dashscope.aliyuncs.com" or _WORKSPACE.fullmatch(host)) and (
                parts.path == "/compatible-mode/v1"
            )
        else:
            official = urlsplit(_DEFAULTS[provider][0])
            trusted = host == official.hostname and parts.path == official.path
        if parts.scheme != "https" or port not in (None, 443) or not trusted:
            raise ExSkillError("预设仅支持官方服务地址。其他兼容服务请使用自定义接口和独立的密钥。")
    return parts


def _resolve(provider, model, base_url, *, for_display=False):
    """Read an old selection for editing without constructing a usable connection."""
    if provider not in _DEFAULTS:
        raise ExSkillError("请选择支持的模型服务或自定义接口。")
    default_url, default_model = _DEFAULTS[provider]
    model = model.strip() or default_model
    base_url = (base_url or default_url).rstrip("/")
    if not model or not model.isprintable():
        raise ExSkillError("请填写有效的模型名称。")
    endpoint = _endpoint(provider, base_url, for_display=for_display)
    if (not for_display and endpoint.hostname == "api.openai.com"
            and model.casefold() == "openai"):
        raise ExSkillError("请在模型名称中填写 OpenAI 提供的模型 ID，例如 gpt-5.4-mini。")
    return model, base_url, endpoint


def _answer(payload):
    try:
        data = json.loads(payload.decode("utf-8"))
        choice = data["choices"][0]
        content = choice["message"]["content"]
        if not isinstance(content, str) or not content.strip():
            raise ValueError
        content.encode("utf-8")  # Reject orphan surrogates before display or persistence.
    except (ValueError, TypeError, KeyError, IndexError, RecursionError):
        raise ExSkillError("模型未返回有效的文本回复。") from None
    if choice.get("finish_reason") not in (None, "stop"):
        raise ExSkillError("模型没有完整生成回复，请检查输入或更换模型。")
    return content.strip()


class Provider:
    """Send one request per completion. Never redirect, retry or persist keys."""

    def __init__(self, provider: str, *, model: str = "", base_url: str = "",
                 api_key: str = "", timeout: float = 60):
        if not all(isinstance(x, str) for x in (provider, model, base_url, api_key)):
            raise ExSkillError("请使用文本配置模型服务。")
        self.provider = provider
        self.model, self.base_url, self._url = _resolve(provider, model, base_url)
        self._key = "" if provider == "ollama" else api_key.strip()
        if not self._key and self._url.hostname not in _LOCAL:
            raise ExSkillError("请提供所选模型服务的 API Key。")
        if re.match(r"(?i)^[a-z][a-z0-9+.-]*://", self._key):
            raise ExSkillError("API Key 栏中填入了网址。请粘贴服务商生成的密钥。")
        if self._key and not re.fullmatch(r"[!-~]+", self._key):
            raise ExSkillError("API Key 格式不正确。")
        if type(timeout) not in (int, float) or not (0 < timeout <= 3600):
            raise ExSkillError("请求超时时间须大于 0 且不超过 3600 秒。")
        self._timeout = timeout

    def complete(self, messages: list) -> str:
        if not isinstance(messages, list) or not messages:
            raise ExSkillError("请提供需要发送的消息。")
        for item in messages:
            if (not isinstance(item, dict) or item.keys() != {"role", "content"}
                    or item["role"] not in ("system", "user", "assistant")
                    or not isinstance(item["content"], str)):
                raise ExSkillError("消息只能包含角色和文本。")
        try:
            payload = json.dumps(
                {"model": self.model, "messages": messages, "stream": False},
                ensure_ascii=False,
            ).encode("utf-8")
        except UnicodeError:
            raise ExSkillError("请求文本含无效字符。") from None

        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        url = self._url
        transport = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
        conn = transport(url.hostname, url.port, timeout=self._timeout)
        try:
            conn.request("POST", url.path + "/chat/completions", body=payload, headers=headers)
            with conn.getresponse() as response:
                status = response.status
                if 300 <= status < 400:
                    raise ExSkillError("模型服务要求重定向，已停止发送。请检查服务地址。")
                if status != 200:
                    raise ExSkillError(_HTTP_ERRORS.get(status, f"模型服务请求失败（HTTP {status}）。"))
                raw = response.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE:
                    raise ExSkillError("模型回复超过大小限制。")
        except (socket.timeout, TimeoutError):
            raise ExSkillError("模型服务请求超时，未自动重试。") from None
        except ssl.SSLError:
            raise ExSkillError("无法建立可信的 HTTPS 连接。") from None
        except (OSError, http.client.HTTPException, UnicodeError):
            raise ExSkillError("连接模型服务失败，请检查网络和服务地址。") from None
        finally:
            conn.close()
        return _answer(raw)
