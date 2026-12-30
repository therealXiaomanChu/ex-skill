"""Read local notes or selected chat samples. No model call or report files."""

import json
from pathlib import Path
from stat import S_ISREG

from ._legacy import qq_parser, social_parser, wechat_parser
from .errors import ExSkillError


MAX_CHARS = 24_000
MAX_FILE_BYTES = 8 * 1024 * 1024


def _wechat_json(path: Path, target: str) -> dict:
    # The legacy JSON reader assumes every record is text, including attachments.
    # Use the existing structured message decoder to check type and direction.
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(rows, dict):
        rows = rows.get("messages", rows.get("data"))
    if not isinstance(rows, list):
        raise ExSkillError("微信 JSON 缺少消息列表。")
    messages = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        body = wechat_parser._json_value(row, "text", "content", "str_content", "StrContent", "message", "msg")
        if not isinstance(body, str):  # Skip nested media and quoted-message objects.
            continue
        if "from" in row and "sender" not in row:
            row = dict(row, sender=row["from"])
        message = wechat_parser._message_from_json_obj(row, target)
        if message:
            messages.append(message)
    return wechat_parser.analyze_messages(messages, target)


def _wechat(path: Path, target: str) -> dict:
    if path.suffix.lower() == ".txt":
        # Strict decoding keeps a damaged header from becoming a different name.
        try:
            with path.open(encoding="utf-8-sig") as stream:
                messages = wechat_parser._parse_txt_lines(stream)
        except UnicodeDecodeError:
            raise ExSkillError("微信 TXT 请先转存为 UTF-8 编码。") from None
        if not messages:
            raise ExSkillError("微信记录无法区分发送者。请改用带时间和姓名的导出，或手动节选为笔记。")
        return wechat_parser.analyze_messages(messages, target)
    fmt = wechat_parser.detect_format(str(path))
    if fmt == "plaintext":
        raise ExSkillError("微信导入支持 TXT、CSV、JSON、HTML 和 SQLite 导出。")
    if fmt == "liuhen":
        return _wechat_json(path, target)
    parser = wechat_parser.PARSERS[fmt]
    result = parser(str(path), target)
    if fmt in ("wechatmsg_csv", "pywxdump") and result.get("sample_messages"):
        # The legacy reader treats direction-only exports as a single chat and
        # supplies the requested name itself. Verify identity without that hint.
        unnamed = parser(str(path), "")
        if not any(m.get("sender") == target for m in unnamed.get("messages", ())):
            raise ExSkillError("微信导出只有收发方向，无法核对联系人。请使用带发送者的导出。")
    return result


def _chat_samples(path: Path, kind: str, target: str) -> str:
    target = (target or "").strip()
    if not target or target == "我":
        raise ExSkillError("导入聊天记录需提供对方的完整昵称或标识。")
    if kind == "wechat":
        result = _wechat(path, target)
    else:
        suffix = path.suffix.lower()
        if suffix not in (".txt", ".mht", ".mhtml"):
            raise ExSkillError("QQ 导入支持 TXT 和 MHT 文件。")
        parser = qq_parser.parse_qq_txt if suffix == ".txt" else qq_parser.parse_qq_mht
        result = parser(str(path), target)
    # Never pass raw_text, messages, sender metadata or diagnostics to a model.
    samples = result.get("sample_messages")
    if not samples:
        raise ExSkillError("没有匹配的聊天样本。请核对完整昵称和导出格式。")
    return "\n".join(samples)


def read_source(path, kind: str, target: str = "") -> str:
    """Return a complete preview of notes or the parser's first 50 matched samples."""
    if kind not in ("notes", "wechat", "qq"):
        raise ExSkillError("资料类型应为 notes、wechat 或 qq。")
    try:
        path = Path(path).expanduser()
        info = path.lstat()
        if not S_ISREG(info.st_mode):
            raise ExSkillError("请选择普通文件，不支持目录或符号链接。")
        if info.st_size > MAX_FILE_BYTES:
            raise ExSkillError("来源文件超过 8 MiB，请先自行节选。")
        if kind == "notes":
            text = social_parser.read_text_auto(str(path))
        else:
            text = _chat_samples(path, kind, target)
        if len(text) > MAX_CHARS:
            raise ExSkillError(f"待发送内容超过 {MAX_CHARS} 字符，请先自行节选。")
        if not text.strip():
            raise ExSkillError("资料中没有可用的文字。")
        if "\ufffd" in text or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
            raise ExSkillError("资料中含无法识别的字符，请转换为 UTF-8 文本后重试。")
        text.encode("utf-8")  # JSON escapes can represent invalid Unicode.
        return text
    except ExSkillError:
        raise
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError,
            wechat_parser.WeChatParseError):
        raise ExSkillError("读取资料失败，请检查文件权限、编码和导出格式。") from None
