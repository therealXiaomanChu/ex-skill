"""Local contact labels and shared sidecar storage, never part of a character prompt."""

from dataclasses import dataclass
import hashlib
import json
import os
import stat
import tempfile
import unicodedata

from .errors import ExSkillError
from .storage import _directory, _linked, _read_text, _validate_slug
from .web_people import pending_contact


def _identity(store, slug):
    # A replacement archive may reuse a deleted character's slug. Prefer its
    # stable creation stamp. Old archives can lack metadata, so fall back to
    # directory identity, never mtime (the old Skill updates files in place).
    folder = store.base_dir / slug
    pending = pending_contact(store, slug)
    if pending:
        return _identity_key(slug, pending["created_at"])
    raw = _read_text(folder / "meta.json", [])
    try:
        meta = json.loads(raw)
    except (ValueError, RecursionError):
        meta = {}
    created = meta.get("created_at") if isinstance(meta, dict) else None
    if not isinstance(created, str) or not created.strip():
        info = folder.lstat()
        created = [info.st_ino, getattr(info, "st_birthtime_ns", None)]
    return _identity_key(slug, created)


def _identity_key(slug, created):
    identity = json.dumps([slug, created], ensure_ascii=True)
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


def _file_info(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ExSkillError("联系人设置必须是独立的普通文件。")
    return info


def checked_identity(store, slug):
    """Reject aliases on case-insensitive filesystems and missing or linked contacts."""
    _validate_slug(slug)
    pending = pending_contact(store, slug)
    if pending:
        return _identity_key(slug, pending["created_at"])
    if (not _directory(store.base_dir) or not _directory(store.base_dir / slug)
            or not any(p.name == slug for p in store.base_dir.iterdir())):
        raise ExSkillError("找不到指定的联系人。")
    return _identity(store, slug)


@dataclass(frozen=True)
class ContactFiles:
    field: str
    label: str
    extension: str
    max_bytes: int

    def _folder(self, store):
        return store.base_dir / (".ex-skill-" + self.field + "s")

    def _path(self, store, slug):
        return self._folder(store) / (_identity(store, slug) + self.extension)

    def _read(self, path):
        if not _directory(path.parent):
            return None
        info = _file_info(path)
        if info is None:
            return None
        if not 0 < info.st_size <= self.max_bytes:
            raise ExSkillError("联系人设置大小异常。")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                raise ExSkillError("联系人设置已改变，请重试。")
            raw = stream.read(info.st_size + 1)
            if len(raw) != info.st_size:
                raise ExSkillError("联系人设置读取不完整。")
        return raw

    def attach(self, store, profiles, decode):
        try:
            if not _directory(self._folder(store)):
                return
        except ExSkillError:
            for row in profiles:
                row["issues"].append(f"{self.label}目录不可用，已使用默认值。")
            return
        for row in profiles:
            try:
                slug = row["slug"]
                _validate_slug(slug)
                if _directory(store.base_dir / slug) or row.get("pending"):
                    raw = self._read(self._path(store, slug))
                    if raw is not None:
                        value = decode(raw)
                        if value:
                            row[self.field] = value
            except (OSError, ValueError):
                row["issues"].append(f"{self.label}暂不可用，已使用默认值。")

    def _checked_path(self, store, slug):
        return self._folder(store) / (checked_identity(store, slug) + self.extension)

    def read(self, store, slug):
        return self._read(self._checked_path(store, slug))

    def write(self, store, slug, raw):
        path = self._checked_path(store, slug)
        if not raw:
            if _directory(path.parent) and _file_info(path) is not None:
                path.unlink()
            return
        if len(raw) > self.max_bytes:
            raise ExSkillError("联系人设置超出大小限制。")
        path.parent.mkdir(mode=0o700, exist_ok=True)
        _directory(path.parent)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = stream.name
                stream.write(raw)
            _file_info(path)
            os.replace(temporary, path)
            temporary = None
        finally:
            if temporary is not None:
                os.unlink(temporary)


_REMARKS = ContactFiles("remark", "备注", ".txt", 40 * 4)
_HIDDEN = ContactFiles("hidden", "聊天隐藏状态", ".flag", 1)


def save_visibility(store, slug, hidden):
    if type(hidden) is not bool:
        raise ExSkillError("请明确选择隐藏或显示聊天。")
    _HIDDEN.write(store, slug, b"1" if hidden else b"")
    return hidden


def attach_visibility(store, profiles):
    def decode(raw):
        if raw != b"1":
            raise ExSkillError("聊天隐藏状态异常。")
        return True

    _HIDDEN.attach(store, profiles, decode)


def _remark(value):
    if not isinstance(value, str):
        raise ExSkillError("请提供备注，恢复原名请传入空字符串。")
    clean = value.strip()
    if len(clean) > 40:
        raise ExSkillError("备注最多 40 个字符。")
    # Check before trimming so a newline-only request cannot erase a label.
    for char in value:
        category = unicodedata.category(char)
        if category in {"Cc", "Cs", "Zl", "Zp"} or (category == "Cf" and char != "\u200d"):
            raise ExSkillError("备注仅支持单行文本，请移除控制字符。")
    return clean


def save_remark(store, slug, value):
    text = _remark(value)
    _REMARKS.write(store, slug, text.encode("utf-8"))
    return text


def attach_remarks(store, profiles):
    _REMARKS.attach(store, profiles, lambda raw: _remark(raw.decode("utf-8")))
