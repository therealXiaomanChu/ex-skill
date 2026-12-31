"""Edit complete local archives without changing the identity of the contact."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from .core import Conversation, MAX_PROFILE, _text
from .errors import ExSkillError
from .storage import _MAX_FILE_BYTES, _archive, _directory, _writer
from .web_contacts import _file_info, checked_identity


# Chat previews share this lock only for their local read, never for inference.
PROFILE_LOCK = threading.RLock()
_PARTS = ("memory.md", "persona.md", "SKILL.md", "meta.json")
_INVALID = "人物档案不完整或无法安全读取，请检查原文件。"
_STALE = "人物档案已在别处修改，请重新打开后再编辑。"


def _original(path):
    # Keep the exact bytes for version_manager, including BOMs and line endings.
    info = _file_info(path)
    if info is None or info.st_size > _MAX_FILE_BYTES:
        raise ExSkillError(_INVALID)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(info, opened) or opened.st_nlink != 1:
            raise ExSkillError(_STALE)
        data = stream.read(info.st_size + 1)
        if len(data) != info.st_size:
            raise ExSkillError(_STALE)
        return data


def _snapshot(store, slug):
    try:
        identity = checked_identity(store, slug)
        folder = store.base_dir / slug
        if not _directory(folder):
            raise ExSkillError("请先填写资料。")
        _directory(folder / "versions")
        revision = hashlib.sha256(identity.encode("ascii"))
        originals = {}
        documents = {}
        for name in _PARTS:
            raw = _original(folder / name)
            originals[name] = raw
            revision.update(hashlib.sha256(raw).digest())
            documents[name] = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        meta = json.loads(documents["meta.json"])
        if not isinstance(meta, dict):
            raise ExSkillError(_INVALID)
        fields = {"memory": documents["memory.md"], "persona": documents["persona.md"],
                  "revision": revision.hexdigest()}
        return fields, originals, meta
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ExSkillError(_INVALID) from None


def read_profile(store, slug):
    """Return both editable documents, independent of the active chat mode."""
    with PROFILE_LOCK:
        return _snapshot(store, slug)[0]


def _write(path, raw):
    # Replacing a private file must never broaden access under a permissive umask.
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
        stream.write(raw)


def _backup(folder, snapshot, version):
    # Match tools/version_manager.py, including repeated saves in the same second.
    versions = folder / "versions"
    versions.mkdir(mode=0o700, exist_ok=True)
    _directory(versions)
    stem = f"{version}_{datetime.now():%Y%m%d_%H%M%S}"
    index = 0
    while True:
        path = versions / (stem if not index else f"{stem}_{index:06d}")
        if not os.path.lexists(path):
            snapshot.rename(path)
            return
        index += 1


def _publish(store, slug, revision, version, draft, backup, restore, changed):
    # Serialize publication across local server processes as well as browser tabs.
    lock = store.base_dir / ".ex-skill-publish"
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise ExSkillError("已有保存锁，请稍后重试。") from None
    try:
        if _snapshot(store, slug)[0]["revision"] != revision:
            raise ExSkillError(_STALE)
        folder = store.base_dir / slug
        _backup(folder, backup, version)
        replaced = []
        try:
            # Keep the directory itself for legacy profiles identified by inode.
            for name in changed:
                os.replace(draft / name, folder / name)
                replaced.append(name)
        except OSError:
            failed = False
            for name in reversed(replaced):
                try:
                    os.replace(restore / name, folder / name)
                except OSError:
                    failed = True
            if failed:
                raise ExSkillError("保存中断，未能完整还原，请从 versions 目录恢复备份。") from None
            raise
    finally:
        lock.rmdir()


def update_profile(store, slug, revision, memory, persona):
    """Stage a complete Skill before backing up and replacing the edited files."""
    _text(memory, "关系记忆", MAX_PROFILE)
    _text(persona, "人物性格", MAX_PROFILE)
    with PROFILE_LOCK:
        fields, originals, meta = _snapshot(store, slug)
        if fields["revision"] != revision:
            raise ExSkillError(_STALE)
        if fields["memory"] == memory and fields["persona"] == persona:
            record = store.read(slug)
            Conversation(record)
            return record

    version = str(meta.get("version", "v0"))
    if not re.fullmatch(r"[\w-][\w.-]{0,99}", version):
        raise ExSkillError("原档案版本号无效，请先检查 meta.json。")
    number = re.search(r"[0-9]+$", version)
    meta["version"] = (version[:number.start()] + str(int(number.group()) + 1)
                       if number else version + ".1")
    meta["updated_at"] = datetime.now(timezone.utc).isoformat()

    try:
        with tempfile.TemporaryDirectory(prefix=".ex-skill-", dir=store.base_dir) as tmp:
            root = Path(tmp)
            draft, backup, restore = root / slug, root / ".backup", root / ".restore"
            for path in (draft, backup, restore):
                path.mkdir(mode=0o700)
            changed = []
            for key, text in (("memory", memory), ("persona", persona)):
                name = key + ".md"
                _write(draft / name, text.encode("utf-8"))
                if fields[key] != text:
                    changed.append(name)
            changed.extend(("SKILL.md", "meta.json"))
            _write(draft / "meta.json", json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8"))
            _writer("combine", tmp, slug)
            result = _archive(draft)
            if result["issues"] or not result["skill"].strip():
                raise ExSkillError("未能生成完整档案，已取消保存。")
            Conversation(result)
            for name, raw in originals.items():
                _write(backup / name, raw)
                if name in changed:
                    _write(restore / name, raw)
            with PROFILE_LOCK:
                _publish(store, slug, revision, version, draft, backup, restore, changed)
            return result
    except (OSError, subprocess.SubprocessError, UnicodeError, RecursionError):
        raise ExSkillError("未能保存资料，请检查磁盘空间、目录权限和 Skill 工具。") from None
