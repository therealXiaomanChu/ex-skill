"""Project-local model and layout settings. Secrets never enter the JSON files."""

from contextlib import contextmanager
import hashlib
import importlib
import json
import os
import sys
import tempfile
import threading

from .errors import ExSkillError
from .provider import Provider, _DEFAULTS, _resolve
from .storage import _directory
from .web_contacts import _file_info


_LOCK = threading.RLock()
_UNAVAILABLE = "系统安全凭据库不可用。请取消勾选记住密钥，或安装 keyring 并解锁系统凭据库。"
_INVALID = "本地模型设置不可用，请检查文件格式及访问权限。"
_MISMATCH = "密钥与当前配置不匹配，请重新输入 API Key。"
_PUBLIC_FIELDS = {"provider", "model", "base_url", "remembered"}
_ACCOUNT = "model-api-key"
UI_LANGUAGES = ("zh-CN", "zh-TW", "en", "ja")


def _vault():
    # Do not invoke keyring's automatic backend discovery. Third-party backends
    # can silently persist credentials in user-readable configuration files.
    backends = {
        "win32": ("Windows", "WinVaultKeyring"),
        "darwin": ("macOS", "Keyring"),
        "linux": ("SecretService", "Keyring"),
    }
    try:
        module, name = backends[sys.platform]
        backend = getattr(importlib.import_module("keyring.backends." + module), name)
        return backend()
    except Exception:
        raise ExSkillError(_UNAVAILABLE) from None


def _service(store):
    # Neither the browser nor the JSON file can select a credential identifier.
    location = os.path.normcase(str(store.base_dir.resolve()))
    return "ex-skill.local." + hashlib.sha256(os.fsencode(location)).hexdigest()


def _secret(vault, service):
    try:
        return vault.get_password(service, _ACCOUNT)
    except Exception:
        raise ExSkillError(_UNAVAILABLE) from None


def _set_secret(vault, service, value):
    try:
        if value is None:
            vault.delete_password(service, _ACCOUNT)
        else:
            vault.set_password(service, _ACCOUNT, value)
    except Exception:
        raise ExSkillError(_UNAVAILABLE) from None
    if _secret(vault, service) != value:
        raise ExSkillError(_UNAVAILABLE)


def _binding(public):
    # Bind the key inside the vault as well. Locally editing the URL in a
    # settings file must never redirect an existing credential to a new site.
    text = json.dumps(public, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _recover(public, saved, raw):
    if not isinstance(raw, str) or public != saved or not saved["remembered"]:
        raise ExSkillError(_MISMATCH)
    binding, _, key = raw.partition(":")
    if not key or binding != _binding(public):
        raise ExSkillError(_MISMATCH)
    return key


def _selection(config, *, for_display=False):
    if not isinstance(config, dict) or type(config.get("remembered", False)) is not bool:
        raise ExSkillError("请先配置模型服务。")
    fields = {k: config.get(k, "") for k in ("provider", "model", "base_url")}
    key = config.get("api_key", "")
    if (not isinstance(key, str) or len(key) > 4096
            or any(not isinstance(v, str) or len(v) > 2048 for v in fields.values())):
        raise ExSkillError("模型设置字段无效。")
    key = key.strip()
    if for_display:
        # The previous UI allowed console URLs. Let the user see and correct a
        # legacy selection, but never create a client or access the vault here.
        fields["model"], fields["base_url"], _ = _resolve(**fields, for_display=True)
        return fields, ""
    # Normalize through the live client, including its preset endpoint checks.
    # A non-secret placeholder permits validating public settings without
    # opening the OS vault. This client is discarded and never used to send.
    client = Provider(**fields, api_key=key or "validation-only")
    if key and (key in (client.model, client.base_url)
                or len(key) >= 6 and (key in client.model or key in client.base_url)):
        raise ExSkillError("请勿在模型名或地址中填写 API Key。")
    return {"provider": client.provider, "model": client.model, "base_url": client.base_url}, key


def _response(public):
    presets = {name: {"base_url": url, "model": model} for name, (url, model) in _DEFAULTS.items()}
    return {"config": public, "presets": presets}


def _private(info):
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ExSkillError(_INVALID)


def _settings_folder(store, *, write=False):
    root = store.base_dir
    if write:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not _directory(root):
        return None
    folder = root / ".ex-skill-settings"
    if write:
        folder.mkdir(mode=0o700, exist_ok=True)
    if not _directory(folder):
        return None
    _private(folder.lstat())
    return folder


@contextmanager
def _settings(store, *, write=False):
    """Serialize local writers across web threads and independent app launches."""
    with _LOCK:
        try:
            folder = _settings_folder(store, write=write)
            if folder is None:
                yield None, None
                return
            path = folder / "model.json"
            lock = folder / ".updating"
            if write:
                try:
                    lock.mkdir(mode=0o700)
                except FileExistsError:
                    raise ExSkillError(
                        "模型设置正在保存，请稍后重试。若程序曾异常退出，请先关闭所有实例，"
                        "再检查 .ex-skill-settings 目录内残留的空目录 .updating。"
                    ) from None
            try:
                yield path, _read(path)
            finally:
                if write:
                    lock.rmdir()
        except OSError:
            raise ExSkillError(_INVALID) from None


def _read_bytes(path):
    info = _file_info(path)
    if info is None:
        return None
    _private(info)
    if not 0 < info.st_size <= 16384:
        raise ExSkillError(_INVALID)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise ExSkillError(_INVALID)
        data = stream.read(info.st_size + 1)
    if len(data) != info.st_size:
        raise ExSkillError(_INVALID)
    return data


def _read(path):
    data = _read_bytes(path)
    if data is None:
        return None
    try:
        public = json.loads(data.decode("utf-8"))
        if not isinstance(public, dict) or set(public) != _PUBLIC_FIELDS:
            raise ValueError
        fields, _ = _selection(public, for_display=True)
        if fields != {k: public[k] for k in fields}:
            raise ValueError
        return public
    except (ValueError, RecursionError):
        raise ExSkillError(_INVALID) from None


def _publish(path, public):
    if public is None:
        path.unlink()
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
            temporary = out.name
            out.write(json.dumps(public, ensure_ascii=False).encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        _file_info(path)
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary:
            os.unlink(temporary)


def request_locale(request):
    # Each tab uses its active interface language, including when set to automatic.
    locale = request.headers.get("x-ex-language")
    return locale if locale in UI_LANGUAGES else "zh-CN"


def ui_language(store):
    """The server port can change. Keep this preference with the local project."""
    try:
        folder = _settings_folder(store)
        raw = _read_bytes(folder / "language.json") if folder else None
        choice = json.loads(raw) if raw else None
        return choice if choice in UI_LANGUAGES else "auto"
    except (OSError, ValueError, RecursionError, ExSkillError):
        return "auto"


def save_language(store, choice):
    if choice not in ("auto", *UI_LANGUAGES):
        raise ExSkillError("请选择支持的界面语言。")
    try:
        with _LOCK:
            folder = _settings_folder(store, write=True)
            if folder is None:
                raise ExSkillError(_INVALID)
            _publish(folder / "language.json", choice)
    except (OSError, ExSkillError):
        raise ExSkillError("无法保存界面语言，请检查本机设置目录的权限。") from None
    return choice


def sidebar_collapsed(store):
    # The launcher changes ports. Keep the flag with this project, outside
    # model.json so it never affects the keyring binding or access to contacts.
    try:
        folder = _settings_folder(store)
        return folder is not None and _read_bytes(folder / "sidebar.json") == b"true"
    except (OSError, ExSkillError):
        return False


def save_sidebar(store, collapsed):
    if type(collapsed) is not bool:
        raise ExSkillError("请明确选择是否折叠会话列表。")
    try:
        folder = _settings_folder(store, write=True)
        if folder is None:
            raise ExSkillError(_INVALID)
        _publish(folder / "sidebar.json", collapsed)
    except (OSError, ExSkillError):
        raise ExSkillError("无法保存会话列表布局，请检查本机设置目录的权限。") from None
    return collapsed


def _change(store, fields, key="", remember=False, reuse=False):
    with _settings(store, write=True) as (path, saved):
        if fields is None and saved is None:
            return _response(None)
        public = dict(fields, remembered=remember) if fields else None
        old = new = None
        if remember and reuse and public != saved:
            raise ExSkillError(_MISMATCH)
        if remember or (saved and saved["remembered"]):
            vault, service = _vault(), _service(store)
            old = _secret(vault, service)
            if remember:
                if reuse:
                    key = _recover(public, saved, old)
                new = _binding(public) + ":" + key
        try:
            if old != new:
                _set_secret(vault, service, new)
            _publish(path, public)
        except (OSError, ExSkillError):
            if old != new:
                try:
                    if _secret(vault, service) != old:
                        _set_secret(vault, service, old)
                except ExSkillError:
                    raise ExSkillError("未能恢复系统凭据，请核对系统凭据库并重新配置。") from None
            raise
        return _response(public)


def get_settings(store):
    with _settings(store) as (_, saved):
        return _response(saved)


def save_settings(store, config, remember: bool):
    if type(remember) is not bool:
        raise ExSkillError("请明确选择是否记住密钥。")
    fields, key = _selection(config)
    reuse = config.get("remembered") is True and not key
    if remember and (fields["provider"] == "ollama" or not (key or reuse)):
        raise ExSkillError("请填写 API Key，或取消勾选记住密钥。")
    return _change(store, fields, key, remember, reuse)


def forget_settings(store):
    if get_settings(store)["config"] is None:
        return _response(None)
    return _change(store, None)


def get_provider(store, config):
    fields, key = _selection(config)
    if config.get("remembered") is True and not key:
        public = dict(fields, remembered=True)
        with _settings(store) as (_, saved):
            if public != saved:
                raise ExSkillError(_MISMATCH)
            key = _recover(public, saved, _secret(_vault(), _service(store)))
    return Provider(**fields, api_key=key)
