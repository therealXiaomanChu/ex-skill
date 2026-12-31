"""A local address book, independent of the original Skill's published roles."""

from datetime import datetime, timezone
import json
import os
import re
import secrets
import tempfile
import unicodedata

from .errors import ExSkillError
from .storage import _directory, _read_text, _validate_slug
from .web_i18n import translate

_ID = re.compile(r"contact_[0-9a-f]{24}")


def _handle(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 128
            or any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp")
                   or (unicodedata.category(c) == "Cf" and c != "\u200d") for c in value)):
        raise ExSkillError("请输入一行账号，最多 128 个字符。")
    return value.strip()


def _folder(store):
    return store.base_dir / ".ex-skill-people"


def add_contact(store, handle):
    """No account lookup, deduplication, model call, message or Skill creation."""
    value = _handle(handle)
    root = store.base_dir
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _directory(root)
    folder = _folder(store)
    folder.mkdir(mode=0o700, exist_ok=True)
    _directory(folder)
    slug = "contact_" + secrets.token_hex(12)
    store.check_new(slug)
    record = {"handle": value, "created_at": datetime.now(timezone.utc).isoformat()}
    path = folder / (slug + ".json")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as out:
            temporary = out.name
            json.dump(record, out, ensure_ascii=False)
        if os.path.lexists(path):
            raise ExSkillError("联系人编号冲突，请重试。")
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary:
            os.unlink(temporary)
    return {"slug": slug}


def local_contact(store, slug):
    """A random ID and creation stamp keep the handle out of model prompts and filenames."""
    if not _ID.fullmatch(slug) or not _directory(store.base_dir) or not _directory(_folder(store)):
        return None
    path = _folder(store) / (slug + ".json")
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    try:
        raw = _read_text(path, [])
        record = json.loads(raw)
        created = record["created_at"]
        if datetime.fromisoformat(created).tzinfo is None:
            raise ValueError
        return {"handle": _handle(record["handle"]), "created_at": created}
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ExSkillError("本地联系人资料已损坏，请检查通讯录文件。") from None


def pending_contact(store, slug):
    _validate_slug(slug)
    if not _directory(store.base_dir) or _directory(store.base_dir / slug):
        return None
    return local_contact(store, slug)


def attach_people(store, profiles, warnings):
    if not _directory(store.base_dir) or not _directory(_folder(store)):
        return
    by_slug = {profile["slug"]: profile for profile in profiles}
    for path in sorted(_folder(store).glob("contact_*.json")):
        slug = path.stem
        if not _ID.fullmatch(slug):
            continue
        try:
            record = local_contact(store, slug)
        except (ExSkillError, OSError):
            warnings.append(f"无法读取本机联系人 {slug}.json，请检查该文件。")
            continue
        if not record:
            continue
        if slug in by_slug:
            # Never attach an old identifier to a replacement (or linked) directory.
            try:
                if store.read(slug)["meta"].get("created_at") == record["created_at"]:
                    by_slug[slug]["handle"] = record["handle"]
                    by_slug[slug]["added"] = record["created_at"]
            except ExSkillError:
                continue
        else:
            profiles.append({"slug": slug, "handle": record["handle"], "name": record["handle"],
                             "added": record["created_at"], "pending": True, "version": "", "issues": []})


def chat_profile(store, slug, locale="zh-CN"):
    if pending_contact(store, slug):
        return {"slug": slug, "name": translate("新联系人", locale),
                "memory": translate("尚未填写共同经历。", locale),
                "persona": translate("尚未填写人物性格。请自然交流，不推测对方的身份或经历。", locale)}
    return store.read(slug)
