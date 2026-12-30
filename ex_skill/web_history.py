"""Local Web transcripts. Storage is separate from the prompt and Skill archives."""

from contextlib import closing, contextmanager
import hashlib
import os
import secrets
import sqlite3
import time

from .core import MODES
from .errors import ExSkillError
from .storage import _directory, _validate_slug
from .web_contacts import _file_info, _identity, checked_identity, save_visibility


_PAGE = 30
_UNAVAILABLE = "本地聊天记录不可用，请检查目录、权限及磁盘空间。"
_STALE = "聊天记录已清空或联系人已更换，请刷新页面。"


def _private(info):
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ExSkillError("本地聊天记录须仅向当前账户开放，请核对文件权限。")


def _database_path(store, write):
    folder = store.base_dir / ".ex-skill-history"
    if not _directory(store.base_dir):
        if write:
            raise ExSkillError(_UNAVAILABLE)
        return None
    if write:
        folder.mkdir(mode=0o700, exist_ok=True)
    if not _directory(folder):
        return None
    _private(folder.lstat())
    path = folder / "chats.sqlite3"
    if write:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
    info = _file_info(path)
    if info is None:
        if write:
            raise ExSkillError(_UNAVAILABLE)
        return None
    _private(info)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = _file_info(folder / (path.name + suffix))
        if sidecar is not None:
            _private(sidecar)
    return path


def _initialize(db):
    db.execute("""CREATE TABLE turns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contact TEXT NOT NULL, mode TEXT NOT NULL,
        question TEXT NOT NULL, reply TEXT NOT NULL,
        sent INTEGER NOT NULL, answered INTEGER NOT NULL
    )""")
    db.execute("CREATE INDEX by_thread ON turns(contact, mode, id)")
    db.execute("CREATE INDEX by_contact ON turns(contact, id)")
    db.execute("""CREATE TABLE epochs (
        contact TEXT NOT NULL, mode TEXT NOT NULL, epoch TEXT NOT NULL,
        PRIMARY KEY(contact, mode)
    )""")
    db.execute("PRAGMA user_version=1")


@contextmanager
def _database(store, *, write=False):
    # Reads do not create files. Snapshot reads tie each page to its own epoch.
    try:
        path = _database_path(store, write)
        if path is None:
            yield None
            return
        uri = path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=3, isolation_level=None)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if write:
                db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                if not write:
                    yield None
                    return
                _initialize(db)
            elif version != 1:
                raise ExSkillError(_UNAVAILABLE)
            yield db
            db.commit()
    except (OSError, sqlite3.Error, OverflowError):
        # An uncommitted transaction rolls back when closing the connection.
        raise ExSkillError(_UNAVAILABLE) from None


def _epoch(db, contact, mode):
    if mode not in MODES:
        raise ExSkillError("未知聊天模式。")
    if db is not None:
        result = db.execute("SELECT epoch FROM epochs WHERE contact=? AND mode=?",
                            (contact, mode)).fetchone()
        if result:
            return result[0]
    return hashlib.sha256(f"{contact}:{mode}".encode("ascii")).hexdigest()


def history(store, slug, mode, before):
    if type(before) is not int or not 1 <= before <= 2**63 - 1:
        raise ExSkillError("请提供有效的历史分页位置。")
    contact = checked_identity(store, slug)
    with _database(store) as db:
        epoch = _epoch(db, contact, mode)
        rows = [] if db is None else db.execute(
            """SELECT id, question, reply, sent, answered FROM turns
               WHERE contact=? AND mode=? AND id<? ORDER BY id DESC LIMIT ?""",
            (contact, mode, before, _PAGE + 1),
        ).fetchall()
    lines = []
    for _, question, reply, sent, answered in reversed(rows[:_PAGE]):
        lines.append({"role": "user", "content": question, "at": sent})
        lines.append({"role": "assistant", "content": reply, "at": answered})
    return {"lines": lines, "before": rows[_PAGE - 1][0] if len(rows) > _PAGE else None,
            "epoch": epoch}


def attach_recent(store, profiles):
    if not profiles:
        return
    try:
        with _database(store) as db:
            if db is None:
                return
            for profile in profiles:
                if profile.get("hidden"):
                    continue
                slug = profile["slug"]
                try:
                    _validate_slug(slug)
                    if not profile.get("pending") and not _directory(store.base_dir / slug):
                        continue
                    contact = _identity(store, slug)
                except (OSError, ValueError):
                    continue
                row = db.execute(
                    """SELECT mode, substr(reply, 1, 100), answered FROM turns
                       WHERE contact=? ORDER BY id DESC LIMIT 1""", (contact,)
                ).fetchone()
                if row:
                    profile["recent"] = {"mode": row[0], "content": row[1], "at": row[2]}
    except ExSkillError:
        # A broken history database must not hide the user's existing Skill files.
        for profile in profiles:
            profile["issues"].append("本地聊天记录暂不可用。")


def clear_history(store, slug, mode=None):
    if mode is not None and mode not in MODES:
        raise ExSkillError("未知聊天模式。")
    contact = checked_identity(store, slug)
    with _database(store, write=True) as db:
        for target in (MODES if mode is None else (mode,)):
            db.execute("DELETE FROM turns WHERE contact=? AND mode=?", (contact, target))
            # Invalidate even an empty thread: its very first reply may be in flight.
            db.execute("INSERT OR REPLACE INTO epochs VALUES (?, ?, ?)",
                       (contact, target, secrets.token_hex(32)))
        if mode is None:
            save_visibility(store, slug, True)


def reply_and_save(store, slug, mode, expected, session, provider, message):
    contact = checked_identity(store, slug)
    with _database(store) as db:
        epoch = _epoch(db, contact, mode)
        if expected is not None and expected != epoch:
            raise ExSkillError(_STALE)

    # No DB connection or lock is held during a potentially slow paid request.
    sent = time.time_ns() // 1_000_000
    reply = session.reply(provider, message, confirmed=True)
    answered = max(sent, time.time_ns() // 1_000_000)
    try:
        with _database(store, write=True) as db:
            if checked_identity(store, slug) != contact or _epoch(db, contact, mode) != epoch:
                return {"reply": reply, "warning": "聊天已清空或联系人已更换，本轮未保存。"}
            db.execute("""INSERT INTO turns (contact, mode, question, reply, sent, answered)
                          VALUES (?, ?, ?, ?, ?, ?)""",
                       (contact, mode, message.strip(), reply, sent, answered))
    except ExSkillError:
        return {"reply": reply, "warning": "已收到回复，但本轮未保存到本地，请检查磁盘和权限。"}
    return {"reply": reply}
