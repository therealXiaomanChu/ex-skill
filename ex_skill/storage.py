"""Read and create the same project-local archives as the existing Skill."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone

from .errors import ExSkillError


_WRITER = Path(__file__).resolve().parents[1] / "tools" / "skill_writer.py"
_FILES = {"memory": "memory.md", "persona": "persona.md", "skill": "SKILL.md"}
_MAX_FILE_BYTES = 8 * 1024 * 1024


def _key(text):
    return unicodedata.normalize("NFKC", text).casefold()


def _validate_slug(slug, *, new=False):
    # Keep safe legacy names readable, even when they contain spaces or emoji.
    if (not isinstance(slug, str) or not slug or slug.startswith(".")
            or slug.endswith((" ", ".")) or re.search(r'[<>:"/\\|?*\x00-\x1f]', slug)):
        raise ExSkillError("代号必须是安全的单个目录名。")
    stem = _key(slug).split(".", 1)[0].rstrip()
    if re.fullmatch(r"con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9]", stem):
        raise ExSkillError("请避开 Windows 保留的设备名称。")
    if new and not re.fullmatch(r"\w[\w-]*", slug):
        raise ExSkillError("新代号只允许字母、数字、下划线和非开头的短横线。")
    if new and len(slug.encode("utf-8")) > 255:
        raise ExSkillError("代号过长，请缩短后再试。")


def _linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        raise ExSkillError("无法访问档案目录，请检查路径及权限。") from None
    if _linked(info) or not stat.S_ISDIR(info.st_mode):
        raise ExSkillError("档案目录必须是普通目录，不能是链接。")
    return True


def _read_text(path, issues):
    try:
        info = path.lstat()
        if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            issues.append(f"{path.name} 不是独立的普通文件，已跳过。")
            return ""
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                issues.append(f"{path.name} 在读取时发生变化，请重试。")
                return ""
            if info.st_size > _MAX_FILE_BYTES:
                issues.append(f"{path.name} 超过单文件 8 MiB 上限，已跳过并保留原文件。")
                return ""
            # Detect a concurrent resize without allocating 8 MiB for small files.
            data = stream.read(info.st_size + 1)
            if len(data) != info.st_size:
                issues.append(f"{path.name} 在读取时发生变化，请重试。")
                return ""
            return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except FileNotFoundError:
        issues.append(f"缺少 {path.name}。")
    except (OSError, UnicodeError):
        issues.append(f"{path.name} 无法读取，请检查权限和 UTF-8 编码。")
    return ""


def _archive(folder):
    issues = []
    raw = _read_text(folder / "meta.json", issues)
    meta = {}
    if not issues:
        try:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError
            meta = parsed
        except (ValueError, RecursionError):
            issues.append("meta.json 不是有效的 JSON 对象。")
    record = {"slug": folder.name, "meta": meta, "issues": issues}
    for key in ("name", "version"):
        value = meta.get(key)
        record[key] = str(value) if value is not None else ""
    for key, filename in _FILES.items():
        record[key] = _read_text(folder / filename, issues)
    return record


def _writer(action, root, slug):
    # Isolate the legacy tool's stdout and sys.exit from CLI and web workers.
    if getattr(sys, "frozen", False):
        args = [sys.executable, "--internal-writer", action, str(root), slug]
    else:
        args = [sys.executable, "-I", "-B", "-X", "utf8", str(_WRITER),
                "--action", action, "--base-dir", str(root), "--slug", slug]
    subprocess.run(
        args, check=True, timeout=30, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


class Store:
    def __init__(self, base_dir):
        self.base_dir = Path(base_dir).expanduser().absolute()

    def _entries(self):
        if not _directory(self.base_dir):
            return []
        try:
            return sorted(self.base_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            raise ExSkillError("无法列出档案，请检查目录权限。") from None

    def list(self):
        rows = []
        for path in self._entries():
            if path.name.startswith("."):
                continue
            try:
                if stat.S_ISREG(path.lstat().st_mode):
                    continue
                record = self.read(path.name)
                rows.append({k: record[k] for k in ("slug", "name", "version", "issues")})
            except (ExSkillError, OSError):
                rows.append({"slug": path.name, "name": "", "version": "",
                             "issues": ["目录不可用，已跳过。"]})
        return rows

    def read(self, slug):
        _validate_slug(slug)
        folder = self.base_dir / slug
        if not _directory(self.base_dir) or not _directory(folder):
            raise ExSkillError("找不到指定的档案。")
        return _archive(folder)

    def check_new(self, slug):
        _validate_slug(slug, new=True)
        if any(_key(p.name) == _key(slug) for p in self._entries()):
            raise ExSkillError("该代号已被占用，请换一个代号。")

    def suggest_slug(self, name):
        """Suggest a portable name without reserving it or reading profile contents."""
        stem = re.sub(r"[^\w-]+", "_", _key(name))[:48].strip("_-") or "contact"
        try:
            _validate_slug(stem, new=True)
        except ExSkillError:  # e.g. a Windows device name
            stem = "contact_" + stem
        taken = {_key(path.name) for path in self._entries()}
        slug, suffix = stem, 2
        while _key(slug) in taken:
            slug = f"{stem}_{suffix}"
            suffix += 1
        _validate_slug(slug, new=True)
        return slug

    def create(self, slug, name, memory, persona, *, details=None, created_at=None):
        self.check_new(slug)
        if not all(isinstance(x, str) and x.strip() for x in (name, memory, persona)):
            raise ExSkillError("请先填写昵称、关系记忆和人物性格。")
        if len(name.splitlines()) != 1 or any(ord(c) < 32 for c in name):
            raise ExSkillError("昵称需要填写在同一行。")
        now = datetime.now(timezone.utc).isoformat()
        if created_at is not None:
            try:
                stamp = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    raise ValueError
            except (AttributeError, TypeError, ValueError):
                raise ExSkillError("联系人创建时间无效。") from None
        meta = {
            "name": name, "slug": slug, "version": "v1", "created_at": created_at or now,
            "updated_at": now, "profile": {}, "tags": {}, "impression": "",
            "memory_sources": [], "corrections_count": 0,
        }
        if details is not None:
            from .intake import ProfileDetails

            if not isinstance(details, ProfileDetails):
                raise ExSkillError("档案信息无效。")
            if details.background:
                meta["profile"]["background"] = details.background
            meta["impression"] = details.impression
            meta["memory_sources"] = list(details.sources)
        try:
            self.base_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            _directory(self.base_dir)
            with tempfile.TemporaryDirectory(prefix=".ex-skill-", dir=self.base_dir) as tmp:
                draft = Path(tmp) / slug
                draft.mkdir(mode=0o700)
                _writer("init", tmp, slug)
                for filename, text in (
                    ("meta.json", json.dumps(meta, ensure_ascii=False, indent=2)),
                    ("memory.md", memory), ("persona.md", persona),
                ):
                    with (draft / filename).open("x", encoding="utf-8", newline="\n") as out:
                        out.write(text)
                _writer("combine", tmp, slug)
                result = _archive(draft)
                if result["issues"] or not result["skill"].strip():
                    raise ExSkillError("新档案不完整，已取消保存。")
                # Serialize only publication, including case-folded collision checks.
                lock = self.base_dir / ".ex-skill-publish"
                try:
                    lock.mkdir(mode=0o700)
                except FileExistsError:
                    raise ExSkillError(
                        "已有保存锁，请稍后重试。若程序曾异常退出，请先关闭所有实例，"
                        "确认没有写入操作后再检查档案根目录中残留的空目录 .ex-skill-publish。"
                    ) from None
                try:
                    self.check_new(slug)
                    draft.rename(self.base_dir / slug)
                finally:
                    lock.rmdir()
                return result
        except (OSError, subprocess.SubprocessError, UnicodeError):
            raise ExSkillError("无法创建档案，请检查权限、磁盘空间和 Skill 工具。") from None
