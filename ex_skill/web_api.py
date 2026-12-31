"""Local UI handlers. Model calls and persistent changes need separate approval."""

import base64
import binascii
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .core import Conversation, Creation, HISTORY_PAIRS, MAX_MESSAGE, MODES, parse_draft
from .errors import ExSkillError
from .intake import Intake
from .provider import Provider
from .sources import MAX_FILE_BYTES, read_source
from .storage import Store
from .web_avatars import profiles_with_avatars, save_avatar
from .web_backgrounds import get_background, save_background
from .web_contacts import attach_remarks, attach_visibility, save_remark, save_visibility
from .web_history import attach_recent, clear_history, history, reply_and_save
from .web_i18n import localize_intake, translate
from .web_materials import pdf_text, photo_time
from .web_people import add_contact, chat_profile, pending_contact
from .web_profiles import PROFILE_LOCK, read_profile, update_profile
from .web_settings import (forget_settings, get_provider, get_settings, request_locale,
                           save_language, save_settings, save_sidebar, sidebar_collapsed)


def _field(data, key, *, optional=False):
    value = data.get(key, "")
    if not isinstance(value, str) or (not optional and not value.strip()):
        raise ExSkillError("缺少必要的文本字段，请检查输入。")
    return value


def _approve(data):
    if data.get("confirmed") is not True:
        raise ExSkillError("请先核对并明确确认。")


def _provider(store, data) -> Provider:
    config = data.get("config")
    if not isinstance(config, dict):
        raise ExSkillError("请先配置模型。")
    return get_provider(store, config)


def _import(data):
    # A browser can send file bytes, never a path to read on the server.
    filename = _field(data, "filename")
    kind = _field(data, "kind")
    if len(filename) > 255 or any(char in filename for char in ("/", "\\", ":", "\0")):
        raise ExSkillError("请重新选择本地文件。")
    suffix = Path(filename).suffix.lower()
    extensions = {
        "wechat": {".txt", ".json", ".csv", ".html", ".htm", ".db", ".sqlite"},
        "qq": {".txt", ".mht", ".mhtml"},
        "notes": {".txt", ".md"},
        "photo": {".jpeg", ".jpg", ".png", ".webp"},
        "pdf": {".pdf"},
    }
    if suffix not in extensions.get(kind, set()):
        raise ExSkillError("文件类型与导入方式不符。")
    try:
        raw = base64.b64decode(_field(data, "data"), validate=True)
    except (binascii.Error, ValueError):
        raise ExSkillError("导入文件编码异常。") from None
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise ExSkillError("请选择不超过 8 MiB 的非空文件。")
    target = _field(data, "target", optional=True)
    if kind in ("notes", "photo", "pdf") and target:
        raise ExSkillError("如需选择联系人，请改用聊天导入。")
    if kind == "photo":
        return {"material": photo_time(raw, suffix)}
    if kind == "pdf":
        return {"material": pdf_text(raw)}
    with TemporaryDirectory(prefix="ex-skill-input-") as directory:
        source = Path(directory) / ("source" + suffix)
        source.write_bytes(raw)
        return {"material": read_source(source, kind, target)}


def _history(items):
    if not isinstance(items, list) or len(items) % 2 or len(items) > HISTORY_PAIRS * 2:
        raise ExSkillError("请提供完整的近期对话。")
    for idx, pair in enumerate(items):
        role = "assistant" if idx % 2 else "user"
        if (not isinstance(pair, dict) or set(pair) != {"role", "content"} or pair["role"] != role
                or len(_field(pair, "content")) > (16000 if idx % 2 else MAX_MESSAGE)):
            raise ExSkillError("对话记录格式有误。")
    return items


def _preview(slug, mode, session):
    # Authorize only the contents shown for this contact and mode. A full
    # archive's edit revision is separate and can never authorize a message.
    snapshot = json.dumps([slug, mode, session.preview], ensure_ascii=False)
    revision = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
    return {"preview": session.preview, "revision": revision}


class _WithHistory:
    """Only replay the bounded text history in the request, never the stored transcript."""

    def __init__(self, provider, history):
        self.provider = provider
        self.history = history

    def complete(self, messages):
        system, user = messages
        return self.provider.complete([system, *self.history, user])


def _execute(store, action, data, locale="zh-CN"):
    if not isinstance(data, dict):
        raise ExSkillError("请检查输入格式。")
    if action == "list":
        warnings = []
        profiles = profiles_with_avatars(store, warnings)
        attach_remarks(store, profiles)
        attach_visibility(store, profiles)
        attach_recent(store, profiles)
        for profile in profiles:
            profile["issues"] = [translate(issue, locale) for issue in profile["issues"]]
        result = {"profiles": profiles, "base_dir": str(store.base_dir),
                  "sidebar_collapsed": sidebar_collapsed(store)}
        if warnings:
            result["warning"] = translate(warnings[0], locale)
        return result
    if action == "language":
        _approve(data)
        return {"language": save_language(store, data.get("language"))}
    if action == "sidebar":
        _approve(data)
        return {"collapsed": save_sidebar(store, data.get("collapsed"))}
    if action == "import":
        return _import(data)
    if action == "add-contact":
        _approve(data)
        return add_contact(store, _field(data, "handle"))
    if action == "intake":
        result = Intake.from_data(data).preview(store)
        return localize_intake(result, locale, data)
    if action == "settings":
        return get_settings(store)
    if action in ("test-connection", "save-settings", "forget-settings"):
        _approve(data)
        if action == "forget-settings":
            return forget_settings(store)
        if action == "save-settings":
            return save_settings(store, data.get("config"), data.get("remember", False))
        # Never use a profile, conversation or user-supplied prompt for this check.
        # A model may echo arbitrary input or instructions. Discard the result.
        _provider(store, data).complete([{"role": "user", "content": "Reply with OK."}])
        return {"ok": True}
    slug = _field(data, "slug")
    if action == "history":
        return history(store, slug, _field(data, "mode"), data.get("before", 2**63 - 1))
    if action in ("clear-history", "delete-history"):
        _approve(data)
        clear_history(store, slug, _field(data, "mode") if action == "clear-history" else None)
        return {"ok": True}
    if action == "visibility":
        _approve(data)
        return {"hidden": save_visibility(store, slug, data.get("hidden"))}
    if action == "get-background":
        return {"background": get_background(store, slug)}
    if action == "background":
        _approve(data)
        return {"background": save_background(store, slug, data.get("background"))}
    if action == "remark":
        _approve(data)
        return {"remark": save_remark(store, slug, data.get("remark"))}
    if action == "avatar":
        _approve(data)
        if not isinstance(data.get("avatar"), str):
            raise ExSkillError("请提供头像，恢复默认头像请传入空字符串。")
        return {"avatar": save_avatar(store, slug, data["avatar"])}
    if action in ("generate", "save"):
        _approve(data)
        store.check_new(slug)
        name = _field(data, "name").strip()
        if action == "generate":
            creation = Creation(name, _field(data, "material"))
            draft = creation.generate(_provider(store, data), confirmed=True)
            return {"memory": draft.memory, "persona": draft.persona}
        # Revalidate the exact text reviewed and possibly edited by the user.
        draft = parse_draft(json.dumps({k: _field(data, k) for k in ("memory", "persona")},
                                       ensure_ascii=False))
        pending = pending_contact(store, slug)
        Intake.from_data(data).save(store, draft, confirmed=True,
                                    created_at=pending["created_at"] if pending else None)
        return {"slug": slug}
    if action == "get-profile":
        return read_profile(store, slug)
    if action == "update-profile":
        _approve(data)
        mode = _field(data, "mode")
        if mode not in MODES:
            raise ExSkillError("未知聊天模式。")
        record = update_profile(store, slug, _field(data, "revision"),
                                _field(data, "memory"), _field(data, "persona"))
        # Render the reviewed result even when the user edited both fields in
        # a single-field mode. Never return the other field in a send preview.
        return _preview(slug, mode, Conversation(record, mode))
    if action in ("preview", "chat"):
        mode = _field(data, "mode")
        with PROFILE_LOCK:
            profile = chat_profile(store, slug, locale)
        session = Conversation(profile, mode)
        preview = _preview(slug, mode, session)
        if action == "preview":
            return preview
        _approve(data)
        if preview["revision"] != _field(data, "revision"):
            raise ExSkillError("角色档案已更改，请重新预览并确认。")
        provider = _WithHistory(_provider(store, data), _history(data.get("history", [])))
        expected = _field(data, "epoch") if "epoch" in data else None
        response = reply_and_save(store, slug, mode, expected, session, provider, _field(data, "message"))
        if "warning" in response:
            response["warning"] = translate(response["warning"], locale)
        return response
    raise ExSkillError("未识别的操作。")


def router_for(base_dir):
    store = Store(base_dir)
    router = APIRouter()

    @router.post("/api/{action}")
    async def handle(action: str, request: Request):
        locale = request_locale(request)
        try:
            data = await request.json()
            result = await run_in_threadpool(_execute, store, action, data, locale)
            return JSONResponse(result)
        except ExSkillError as exc:
            return JSONResponse({"error": translate(str(exc), locale)}, status_code=400)
        except (ValueError, TypeError, RecursionError, OSError, OverflowError):
            return JSONResponse({"error": translate("请求未完成，请检查输入和本地档案。", locale)}, status_code=400)

    return router
