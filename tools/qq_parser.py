#!/usr/bin/env python3
"""QQ 聊天记录解析器

支持格式：
- QQ 消息管理器导出的 txt（UTF-8 / UTF-8 BOM / GBK / GB18030 / UTF-16）
- QQ 消息管理器导出的 mht（MIME multipart，quoted-printable / base64，
  常见 charset 为 GBK/GB18030 或 UTF-8）

Usage:
    python3 qq_parser.py --file <path> --target <name> --output <output_path>
"""

import argparse
import email
import os
import re
import sys
from email import policy
from email.errors import MessageError
from html import unescape
from pathlib import Path
from typing import Optional


# QQ 消息管理器在中文 Windows 上把「ANSI」存成 GBK。GB18030 是 GBK/GB2312 的超集，
# 且 Python 自带的 gb2312 编解码器比实际导出更严，所以中文 ANSI 统一按 gb18030 解。
_CHARSET_ALIASES = {
    'gb2312': 'gb18030',
    'gb-2312': 'gb18030',
    'gb_2312': 'gb18030',
    'csgb2312': 'gb18030',
    'euc-cn': 'gb18030',
    'euc_cn': 'gb18030',
    'cn-gb': 'gb18030',
    'gbk': 'gb18030',
    'x-gbk': 'gb18030',
    'cp936': 'gb18030',
    'ms936': 'gb18030',
    'windows-936': 'gb18030',
    'gb18030': 'gb18030',
    'ansi': 'gb18030',
    'utf8': 'utf-8',
    'utf-8': 'utf-8',
    'utf_8': 'utf-8',
    'unicode': 'utf-16',
    'utf-16': 'utf-16',
    'utf16': 'utf-16',
    'utf-16le': 'utf-16-le',
    'utf_16_le': 'utf-16-le',
    'utf-16be': 'utf-16-be',
    'utf_16_be': 'utf-16-be',
}

_MIME_HEADER_RE = re.compile(
    br'(?im)^(?:MIME-Version|Content-Type|Content-Transfer-Encoding)\s*:'
)

# TXT：时间戳在前。MHT 表格/div 里常见「昵称在前、时间在后」。
_TS_SENDER_RE = re.compile(
    r'^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(.+?)(?:\((\d+)\))?\s*$'
)
_SENDER_TS_RE = re.compile(
    r'^(.+?)(?:\((\d+)\))?\s+(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s*$'
)

_STYLE_SCRIPT_RE = re.compile(
    r'<(script|style)\b[^>]*>.*?</\1\s*>', re.I | re.S
)
_COMMENT_RE = re.compile(r'<!--.*?-->', re.S)
_BR_RE = re.compile(r'<br\b[^>]*>', re.I)
_BLOCK_END_RE = re.compile(
    r'</(?:tr|div|p|li|h[1-6]|table|thead|tbody|tfoot|head|body|html|'
    r'title|blockquote|section|article|caption)\s*>',
    re.I,
)
_CELL_END_RE = re.compile(r'</(?:td|th)\s*>', re.I)
_TAG_RE = re.compile(r'<[^>]+>')


def _normalize_charset(charset: Optional[str]) -> Optional[str]:
    if not charset:
        return None
    name = charset.strip().strip('"\'').lower()
    return _CHARSET_ALIASES.get(name, name)


def _utf16_encoding_from_nulls(data: bytes) -> Optional[str]:
    """Return utf-16-le/be when NUL bytes look like UTF-16 text without a BOM.

    GB18030 can swallow UTF-16 bytes (NUL is a legal single byte), so this
    check has to run before a NUL-riddled gb18030 decode is accepted.
    """
    if len(data) < 8 or len(data) % 2 != 0:
        return None
    sample = data[:4096]
    if len(sample) % 2:
        sample = sample[:-1]
    pairs = len(sample) // 2
    even_zero = 0
    odd_zero = 0
    for i in range(0, len(sample), 2):
        even_zero += sample[i] == 0
        odd_zero += sample[i + 1] == 0
    if odd_zero >= 4 and odd_zero / pairs >= 0.2 and odd_zero > even_zero * 4:
        return 'utf-16-le'
    if even_zero >= 4 and even_zero / pairs >= 0.2 and even_zero > odd_zero * 4:
        return 'utf-16-be'
    return None


def decode_bytes_auto(data: bytes) -> str:
    """Decode raw bytes: BOM, then strict UTF-8, GB18030, UTF-16, then replace.

    Order:
    1. UTF-8 BOM (`utf-8-sig`) and UTF-16 LE/BE BOM (`utf-16`)
    2. strict UTF-8
    3. gb18030 (superset of GBK/GB2312)
    4. UTF-16 LE/BE when a NUL-byte heuristic matches
    5. UTF-8 with ``errors='replace'``
    """
    if not data:
        return ''

    if data.startswith(b'\xef\xbb\xbf'):
        try:
            return data.decode('utf-8-sig')
        except UnicodeDecodeError:
            pass

    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        try:
            return data.decode('utf-16')
        except UnicodeDecodeError:
            pass

    # A successful decode that still contains NUL is not chat text. UTF-16
    # without a BOM looks like that to both UTF-8 (if it fails closed) and
    # GB18030 (which accepts the NUL bytes), so keep those candidates only
    # when they are free of NULs.
    for encoding in ('utf-8', 'gb18030'):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if '\x00' not in text:
            return text

    utf16_encoding = _utf16_encoding_from_nulls(data)
    if utf16_encoding is not None:
        try:
            return data.decode(utf16_encoding)
        except UnicodeDecodeError:
            pass

    return data.decode('utf-8', errors='replace')


def read_text_auto(filepath) -> str:
    """Read a text file, detecting UTF-8, GB18030/GBK, and UTF-16."""
    return decode_bytes_auto(Path(filepath).read_bytes())


def decode_text_bytes(data: bytes, charset: Optional[str] = None) -> str:
    """Decode a MIME part with its declared charset, else auto-detect."""
    if not data:
        return ''
    normalized = _normalize_charset(charset)
    if normalized:
        try:
            return data.decode(normalized)
        except (LookupError, UnicodeDecodeError):
            pass
    return decode_bytes_auto(data)


def _match_header(line: str, sender_first: bool):
    match = _TS_SENDER_RE.match(line)
    if match:
        return match.group(1), match.group(2).strip()
    if sender_first:
        alt = _SENDER_TS_RE.match(line)
        if alt:
            return alt.group(3), alt.group(1).strip()
    return None


def _parse_messages(text: str, sender_first: bool = False) -> list:
    messages = []
    current_msg = None

    for raw_line in text.splitlines():
        line = raw_line.replace('\ufeff', '')
        probe = line.strip() if sender_first else line
        parsed = _match_header(probe, sender_first)
        if parsed:
            if current_msg:
                messages.append(current_msg)
            timestamp, sender = parsed
            current_msg = {
                'timestamp': timestamp,
                'sender': sender,
                'content': '',
            }
            continue
        if current_msg and probe.strip() and not probe.startswith('==='):
            piece = probe if sender_first else line
            if current_msg['content']:
                current_msg['content'] += '\n'
            current_msg['content'] += piece

    if current_msg:
        messages.append(current_msg)
    return messages


def _summarize(messages: list, target_name: str) -> dict:
    target_msgs = [m for m in messages if target_name in m.get('sender', '')]
    all_target_text = ' '.join(
        m['content'] for m in target_msgs if m.get('content')
    )
    return {
        'target_name': target_name,
        'total_messages': len(messages),
        'target_messages': len(target_msgs),
        'sample_messages': [
            m['content'] for m in target_msgs[:50] if m.get('content')
        ],
        'raw_text': all_target_text[:10000],
    }


def parse_qq_txt(file_path: str, target_name: str) -> dict:
    """解析 QQ 导出的 txt 格式

    典型格式：
    消息记录（此消息记录为文本格式，不包含图片等多媒体消息）

    消息分组:我的好友
    ================================================================
    消息对象:张三
    ================================================================

    2024-01-15 20:30:45 张三(123456)
    今天好累

    2024-01-15 20:31:02 我(654321)
    怎么了
    """
    text = read_text_auto(file_path)
    return _summarize(_parse_messages(text), target_name)


def _html_to_text(html: str) -> str:
    """Drop style/script, turn block breaks into newlines, unescape entities."""
    html = html.lstrip('\ufeff')
    html = _STYLE_SCRIPT_RE.sub('', html)
    html = _COMMENT_RE.sub('', html)
    html = _BR_RE.sub('\n', html)
    html = _BLOCK_END_RE.sub('\n', html)
    # Cells in one row belong to the same line (time + sender).
    html = _CELL_END_RE.sub(' ', html)
    html = _TAG_RE.sub('', html)
    html = unescape(html)
    html = html.replace('\xa0', ' ').replace('\u3000', ' ')

    lines = []
    for line in html.splitlines():
        lines.append(re.sub(r'[ \t]+', ' ', line).strip())
    text = '\n'.join(lines)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def _is_mime_message(raw: bytes) -> bool:
    """True when the bytes look like an MHT/MIME document, not bare HTML."""
    head = raw.lstrip(b'\xef\xbb\xbf \t\r\n')
    if head.startswith((b'\xff\xfe', b'\xfe\xff')):
        return False
    header_end = re.search(br'\r?\n\r?\n', head)
    header_zone = head[:header_end.start()] if header_end else head[:800]
    return _MIME_HEADER_RE.search(header_zone) is not None


def _decode_part(part) -> str:
    try:
        payload = part.get_payload(decode=True)
    except (MessageError, TypeError, ValueError):
        return ''
    if payload is None:
        raw_payload = part.get_payload(decode=False)
        if isinstance(raw_payload, str):
            return raw_payload
        return ''
    if isinstance(payload, str):
        return payload
    if not isinstance(payload, (bytes, bytearray)):
        return ''
    charset = part.get_content_charset()
    return decode_text_bytes(bytes(payload), charset)


def _markup_from_mime(raw: bytes) -> str:
    """Collect text/html parts (or text/plain if there is no HTML part)."""
    message = email.message_from_bytes(raw, policy=policy.default)
    html_parts = []
    plain_parts = []
    parts = list(message.walk()) if message.is_multipart() else [message]
    for part in parts:
        if part.is_multipart():
            continue
        ctype = (part.get_content_type() or '').lower()
        if ctype not in ('text/html', 'text/plain'):
            continue
        text = _decode_part(part)
        if not text.strip():
            continue
        if ctype == 'text/html':
            html_parts.append(text)
        else:
            plain_parts.append(text)
    chunks = html_parts or plain_parts
    return '\n'.join(chunks)


def parse_qq_mht(file_path: str, target_name: str) -> dict:
    """解析 QQ 导出的 mht（MIME + HTML），也接受没有 MIME 头的纯 HTML。"""
    raw = Path(file_path).read_bytes()
    markup = ''
    if _is_mime_message(raw):
        try:
            markup = _markup_from_mime(raw)
        except MessageError:
            markup = ''
    # 纯 HTML 被存成 .mht，或 MIME 里没有可用的文本 part：按字节自动探测编码。
    if not markup.strip():
        markup = read_text_auto(file_path)

    clean = _html_to_text(markup)
    messages = _parse_messages(clean, sender_first=True)
    result = _summarize(messages, target_name)
    result['format'] = 'mht'
    result['note'] = 'MHT 格式，已提取纯文本'
    result['raw_text'] = clean[:20000]
    return result


def main():
    parser = argparse.ArgumentParser(description='QQ 聊天记录解析器')
    parser.add_argument('--file', required=True, help='输入文件路径')
    parser.add_argument('--target', required=True, help='前任的名字/昵称')
    parser.add_argument('--output', required=True, help='输出文件路径')

    args = parser.parse_args()

    if not os.path.exists(args.file):
        print(f"错误：文件不存在 {args.file}", file=sys.stderr)
        sys.exit(1)

    ext = Path(args.file).suffix.lower()
    if ext == '.mht' or ext == '.mhtml':
        result = parse_qq_mht(args.file, args.target)
    else:
        result = parse_qq_txt(args.file, args.target)

    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    with open(args.output, 'w', encoding='utf-8') as f:
        f.write(f"# QQ 聊天记录分析 — {args.target}\n\n")
        f.write(f"总消息数：{result.get('total_messages', 'N/A')}\n")
        f.write(f"ta的消息数：{result.get('target_messages', 'N/A')}\n\n")

        if result.get('sample_messages'):
            f.write("## 消息样本\n")
            for i, msg in enumerate(result['sample_messages'], 1):
                f.write(f"{i}. {msg}\n")
        elif result.get('raw_text'):
            f.write("## 原始文本（截取）\n\n")
            f.write(result['raw_text'][:10000])

    print(f"分析完成，结果已写入 {args.output}")


if __name__ == '__main__':
    main()
