#!/usr/bin/env python3
"""微信聊天记录解析器
支持的输入格式：
- txt（WeChatMsg 文本导出，或纯文本粘贴）
- csv（WeChatMsg / MemoTrace 表格导出）
- html / htm（WeChatMsg 网页导出）
- json（留痕等结构化导出）
- sqlite / db（PyWxDump 解密后的微信消息库）

Usage:
    python3 wechat_parser.py --file <path> --target <name> --output <output_path> [--format auto]
"""

import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys
from datetime import datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional


class WeChatParseError(Exception):
    """解析失败。消息是可以直接展示给用户的中文说明。"""


_DB_UNREADABLE = (
    '无法读取该 SQLite 数据库（文件可能仍被微信加密，或已损坏）。'
    '请先用 PyWxDump 解密，或将聊天记录导出为 txt、csv、html 后再解析。'
)
_DB_NO_TABLE = (
    '数据库中没有找到可识别的消息表（MSG）。'
    '请确认这是 PyWxDump 解密后的微信消息库，或将聊天记录导出为 txt、csv、html 后再解析。'
)
_DB_NO_CONTENT = (
    '消息表中没有可识别的内容字段（如 StrContent）。'
    '请确认数据库已解密，或将聊天记录导出为 txt、csv、html 后再解析。'
)

# 表头归一化：小写英文 / 中文列名 → 内部字段
_COLUMN_MAP = {
    'nickname': 'nickname',
    '昵称': 'nickname',
    'remark': 'remark',
    '备注': 'remark',
    'sender': 'sender',
    'strtalker': 'talker',
    'talker': 'talker',
    '发送者': 'sender_explicit',
    '发信人': 'sender_explicit',
    'issender': 'is_sender',
    'issend': 'is_sender',
    'is_sender': 'is_sender',
    'is_send': 'is_sender',
    'strtime': 'strtime',
    'time': 'strtime',
    'createtime': 'createtime',
    'create_time': 'createtime',
    'timestamp': 'createtime',
    '时间': 'time_of_day',
    '日期': 'date',
    'strcontent': 'content',
    'content': 'content',
    'message': 'content',
    'msg': 'content',
    '内容': 'content',
    '消息内容': 'content',
    'type': 'type',
    '类型': 'type',
    '消息类型': 'type',
    'type_name': 'type_name',
    'typename': 'type_name',
    '类型名称': 'type_name',
    'subtype': 'subtype',
    'sub_type': 'subtype',
    '子类型': 'subtype',
}

_CONTENT_HEADERS = {'strcontent', 'content', 'message', 'msg', '内容', '消息内容'}
_TIME_HEADERS = {'strtime', 'createtime', 'create_time', 'timestamp', 'time', '时间', '日期'}
_SENDER_HEADERS = {
    'nickname', '昵称', 'remark', '备注', 'sender', 'strtalker', 'talker',
    '发送者', '发信人', 'issender', 'issend', 'is_sender', 'is_send',
}

_NON_TEXT_TYPES = {3, 34, 42, 43, 47, 48, 50, 10000, 10002}
_NON_TEXT_49_SUBTYPES = {3, 5, 6, 8, 19, 33, 36, 63, 87, 88, 2000, 2003}
_TEXT_TYPE_NAMES = {'文本', '文字', 'text', '类文本消息', '带有引用的文本', '引用'}
_NON_TEXT_NAME_KEYS = (
    '图片', '图像', '语音', '视频', '表情', '系统', '撤回', '文件', '链接',
    '位置', '名片', '通话', '红包', '转账', 'image', 'voice', 'video',
    'emoji', 'system', 'file', 'sticker',
)
_PLACEHOLDERS = {
    '[图片]', '[图像]', '[语音]', '[视频]', '[动画表情]', '[表情]',
    '[文件]', '[链接]', '[名片]', '[位置]', '[系统消息]',
}

_TXT_MSG_RE = re.compile(r'^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+(.+)$')
_JS_MSG_RE = re.compile(
    r"\{\s*type\s*:\s*(?P<type>-?\d+)\s*,\s*"
    r"text\s*:\s*(?P<q1>['\"])(?P<text>(?:\\.|(?!(?P=q1)).)*)(?P=q1)\s*,\s*"
    r"is_send\s*:\s*(?P<is_send>\d+)\s*,\s*"
    r"avatar_path\s*:\s*(?P<q2>['\"])(?P<avatar>(?:\\.|(?!(?P=q2)).)*)(?P=q2)\s*,\s*"
    r"timestamp\s*:\s*(?P<timestamp>\d+(?:\.\d+)?)\s*,\s*"
    r"is_chatroom\s*:\s*\d+\s*,\s*"
    r"displayname\s*:\s*(?P<q3>['\"])(?P<name>(?:\\.|(?!(?P=q3)).)*)(?P=q3)",
    re.DOTALL,
)
_TITLE_RE = re.compile(
    r'<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>',
    re.IGNORECASE | re.DOTALL,
)

_SENDER_CLASS = {'nickname', 'displayname', 'sender', 'name', 'nick'}
_TIME_CLASS = {'time', 'timestamp', 'date', 'strtime'}
_CONTENT_CLASS = {'content', 'msg', 'text', 'strcontent'}


def detect_format(file_path: str) -> str:
    """自动检测文件格式"""
    ext = Path(file_path).suffix.lower()

    if ext == '.json':
        return 'liuhen'  # 留痕导出
    elif ext == '.csv':
        return 'wechatmsg_csv'
    elif ext == '.html' or ext == '.htm':
        return 'wechatmsg_html'
    elif ext == '.db' or ext == '.sqlite':
        return 'pywxdump'
    elif ext == '.txt':
        # 尝试区分 WeChatMsg txt 和纯文本
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            first_lines = f.read(2000)
        # WeChatMsg 格式通常有时间戳模式
        if re.search(r'\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}', first_lines):
            return 'wechatmsg_txt'
        return 'plaintext'
    else:
        return 'plaintext'


def normalize_timestamp(value) -> str:
    """把各种时间写成下游使用的 YYYY-MM-DD HH:MM:SS。

    WeChatMsg 文本导出行首就是这个格式。CreateTime 这类纯数字按 Unix
    时间处理（13 位及以上视为毫秒）。
    """
    if value is None:
        return ''
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='ignore')
    text = str(value).strip()
    if not text:
        return ''

    if re.fullmatch(r'\d+(\.\d+)?', text):
        num = float(text)
        if num > 1e14:
            num /= 1e6
        elif num > 1e12:
            num /= 1000.0
        if num >= 1_000_000_000:
            try:
                return datetime.fromtimestamp(num).strftime('%Y-%m-%d %H:%M:%S')
            except (OverflowError, OSError, ValueError):
                return text
        return text

    candidates = [text, re.sub(r'\.\d+', '', text)]
    formats = (
        '%Y-%m-%d %H:%M:%S',
        '%Y/%m/%d %H:%M:%S',
        '%Y-%m-%d %H:%M',
        '%Y/%m/%d %H:%M',
        '%Y-%m-%dT%H:%M:%S',
        '%Y年%m月%d日 %H:%M:%S',
        '%Y年%m月%d日 %H:%M',
        '%Y年%m月%d日%H:%M:%S',
        '%Y-%m-%d',
        '%Y/%m/%d',
    )
    for candidate in candidates:
        for fmt in formats:
            try:
                parsed = datetime.strptime(candidate, fmt)
            except ValueError:
                continue
            if fmt in ('%Y-%m-%d', '%Y/%m/%d'):
                return parsed.strftime('%Y-%m-%d 00:00:00')
            return parsed.strftime('%Y-%m-%d %H:%M:%S')
    return text


def _read_text(file_path: str) -> str:
    """按 utf-8-sig（含 BOM）读取，失败再试 gb18030。"""
    raw = Path(file_path).read_bytes()
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='ignore')


def _clean(value) -> str:
    if value is None:
        return ''
    if isinstance(value, bytes):
        value = value.decode('utf-8', errors='ignore')
    return str(value).strip()


def _looks_like_wxid(value: str) -> bool:
    text = _clean(value).lower()
    if not text:
        return False
    return (
        text.startswith('wxid_')
        or text.startswith('gh_')
        or text.endswith('@chatroom')
        or text.endswith('@openim')
    )


def _human_name(value: str) -> str:
    text = _clean(value)
    if text and not _looks_like_wxid(text):
        return text
    return ''


def _is_self(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) == 1
    return _clean(value).lower() in {'1', 'true', 'yes', 'y', '是'}


def _unescape_js(text: str) -> str:
    out = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == '\\' and index + 1 < len(text):
            nxt = text[index + 1]
            mapping = {'n': '\n', 'r': '\r', 't': '\t', "'": "'", '"': '"', '\\': '\\'}
            out.append(mapping.get(nxt, nxt))
            index += 2
            continue
        out.append(char)
        index += 1
    return unescape(''.join(out))


def _looks_like_xml(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith('<') and bool(re.search(r'</\w+>\s*$', stripped))


def _extract_visible_text(content) -> str:
    text = unescape(_clean(content))
    if not text:
        return ''
    if '<title>' in text.lower():
        matched = _TITLE_RE.search(text)
        if matched:
            title = unescape(matched.group(1)).strip()
            if title:
                return title
    if _looks_like_xml(text):
        return ''
    if text in _PLACEHOLDERS:
        return ''
    return text


def _type_name_verdict(name: str):
    """文本名返回 True，非文本名返回 False，认不出返回 None。"""
    if not name:
        return None
    lowered = name.lower()
    if lowered in _TEXT_TYPE_NAMES or name in _TEXT_TYPE_NAMES:
        return True
    if any(key in lowered for key in _NON_TEXT_NAME_KEYS):
        return False
    return None


def _is_text_message(msg_type, subtype, type_name, content) -> bool:
    named = _type_name_verdict(_clean(type_name))
    if named is not None:
        return named

    raw_type = _clean(msg_type)
    if not raw_type:
        return True
    try:
        type_id = int(float(raw_type))
    except ValueError:
        # 中文表头「类型」里经常直接写「文本 / 图片」，不是数字。
        named = _type_name_verdict(raw_type)
        return True if named is None else named
    if type_id in _NON_TEXT_TYPES or type_id == 0:
        return False
    if type_id == 49:
        raw_sub = _clean(subtype)
        sub_id = None
        if raw_sub:
            try:
                sub_id = int(float(raw_sub))
            except ValueError:
                sub_id = None
        if sub_id in _NON_TEXT_49_SUBTYPES:
            return False
        body = _clean(content)
        if _looks_like_xml(body) and '<title>' not in body.lower() and '<des>' not in body.lower():
            return False
        return True
    if type_id == 1:
        return True
    body = _clean(content)
    if _looks_like_xml(body):
        return False
    return True


def _canonicalize_row(row: dict) -> dict:
    canon = {}
    for key, value in row.items():
        if key is None:
            continue
        norm = str(key).strip().lstrip('\ufeff').lower()
        field = _COLUMN_MAP.get(norm)
        if not field:
            continue
        if field in canon and _clean(canon[field]) != '':
            continue
        canon[field] = value
    return canon


def _row_timestamp(row: dict) -> str:
    date = _clean(row.get('date'))
    clock = _clean(row.get('time_of_day'))
    if date and clock:
        return normalize_timestamp(f'{date} {clock}')
    strtime = _clean(row.get('strtime'))
    if strtime and not re.fullmatch(r'\d+(\.\d+)?', strtime):
        return normalize_timestamp(strtime)
    created = _clean(row.get('createtime'))
    if created:
        return normalize_timestamp(created)
    if strtime:
        return normalize_timestamp(strtime)
    if clock:
        return normalize_timestamp(clock)
    if date:
        return normalize_timestamp(date)
    return ''


def _partner_mode(rows: list) -> tuple:
    """IsSender 存在且姓名列全表同一个值时，把这个名字当成对方而不是每一行的发送者。

    WeChatMsg 的 NickName / Sender 会随 IsSender 变化（自己一条、对方一条）。
    有的导出则每一行都写着同一个联系人昵称，真正区分发送者的是 IsSender。
    """
    explicit = []
    for row in rows:
        name = _human_name(row.get('sender_explicit'))
        if name:
            explicit.append(name)
    if len(set(explicit)) > 1:
        return False, ''

    has_flag = any(_clean(row.get('is_sender')) != '' for row in rows if 'is_sender' in row)
    if not has_flag:
        return False, ''

    for key in ('nickname', 'remark', 'sender', 'sender_explicit'):
        names = []
        for row in rows:
            name = _human_name(row.get(key))
            if name:
                names.append(name)
        if len(set(names)) > 1:
            return False, ''

    partner = ''
    for key in ('nickname', 'remark', 'sender', 'sender_explicit'):
        for row in rows:
            name = _human_name(row.get(key))
            if name:
                partner = name
                break
        if partner:
            break
    return True, partner


def _received_identity(talker, partner_name, target_name, contact_map, unique_partner, allow_target_fallback):
    if talker and contact_map.get(talker):
        return contact_map[talker]
    if partner_name:
        return partner_name
    if unique_partner:
        return unique_partner
    if talker and not _looks_like_wxid(talker):
        return talker
    if allow_target_fallback and target_name:
        return target_name
    return talker or '对方'


def _resolve_sender(row, partner_mode, partner_name, target_name, contact_map, unique_partner, allow_target_fallback):
    explicit = _human_name(row.get('sender_explicit'))
    nickname = _human_name(row.get('nickname'))
    remark = _human_name(row.get('remark'))
    sender = _human_name(row.get('sender'))
    talker = _clean(row.get('talker'))
    has_flag = 'is_sender' in row and _clean(row.get('is_sender')) != ''

    if partner_mode and has_flag:
        if _is_self(row.get('is_sender')):
            return '我'
        return _received_identity(
            talker, partner_name, target_name, contact_map, unique_partner, allow_target_fallback
        )

    for candidate in (explicit, nickname, remark, sender):
        if candidate:
            return candidate

    if has_flag:
        if _is_self(row.get('is_sender')):
            return '我'
        return _received_identity(
            talker, partner_name, target_name, contact_map, unique_partner, allow_target_fallback
        )

    if talker and contact_map.get(talker):
        return contact_map[talker]
    if talker and not _looks_like_wxid(talker):
        return talker
    if unique_partner:
        return unique_partner
    return target_name or talker or ''


def _messages_from_rows(rows, target_name, contact_map=None, unique_partner='', allow_target_fallback=False):
    contact_map = contact_map or {}
    partner_mode, partner_name = _partner_mode(rows)
    if not unique_partner and partner_mode and partner_name:
        unique_partner = partner_name

    messages = []
    for row in rows:
        raw_content = row.get('content')
        if not _is_text_message(row.get('type'), row.get('subtype'), row.get('type_name'), raw_content):
            continue
        content = _extract_visible_text(raw_content)
        if not content:
            continue
        sender = _resolve_sender(
            row,
            partner_mode,
            partner_name,
            target_name,
            contact_map,
            unique_partner,
            allow_target_fallback,
        )
        messages.append({
            'timestamp': _row_timestamp(row),
            'sender': sender,
            'content': content,
        })
    return messages


def _parse_txt_lines(lines) -> list:
    messages = []
    current_msg = None
    for line in lines:
        line = line.rstrip('\n')
        match = _TXT_MSG_RE.match(line)
        if match:
            if current_msg:
                messages.append(current_msg)
            timestamp, sender = match.groups()
            current_msg = {
                'timestamp': timestamp,
                'sender': sender.strip(),
                'content': ''
            }
        elif current_msg and line.strip():
            if current_msg['content']:
                current_msg['content'] += '\n'
            current_msg['content'] += line
    if current_msg:
        messages.append(current_msg)
    return messages


def parse_wechatmsg_txt(file_path: str, target_name: str) -> dict:
    """解析 WeChatMsg 导出的 txt 格式

    典型格式：
    2024-01-15 20:30:45 张三
    今天好累啊

    2024-01-15 20:31:02 我
    怎么了？
    """
    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
        messages = _parse_txt_lines(f)
    return analyze_messages(messages, target_name)


def _headers_recognized(fieldnames) -> bool:
    if not fieldnames:
        return False
    norms = set()
    for name in fieldnames:
        if name is None:
            continue
        norms.add(str(name).strip().lstrip('\ufeff').lower())
    known = norms & set(_COLUMN_MAP)
    has_content = bool(known & _CONTENT_HEADERS)
    has_party_or_time = bool(known & (_SENDER_HEADERS | _TIME_HEADERS))
    return has_content and has_party_or_time


def parse_wechatmsg_csv(file_path: str, target_name: str) -> dict:
    """解析 WeChatMsg / MemoTrace 的 CSV 导出。

    认不出表头时给出警告，并改按 WeChatMsg 文本格式再试一次，
    避免静默走纯文本分支、把统计写成 N/A。
    """
    text = _read_text(file_path)
    try:
        reader = csv.DictReader(io.StringIO(text))
        fieldnames = reader.fieldnames
        raw_rows = list(reader)
    except csv.Error as exc:
        print(
            f'警告：CSV 解析失败（{exc}），尝试按 WeChatMsg 文本格式解析。',
            file=sys.stderr,
        )
        return parse_wechatmsg_txt(file_path, target_name)

    if not _headers_recognized(fieldnames):
        print(
            '警告：CSV 表头无法识别（未找到发送者、时间或内容列），'
            '尝试按 WeChatMsg 文本格式解析。',
            file=sys.stderr,
        )
        return parse_wechatmsg_txt(file_path, target_name)

    rows = []
    for raw in raw_rows:
        if not raw:
            continue
        rows.append(_canonicalize_row(raw))
    messages = _messages_from_rows(
        rows,
        target_name,
        unique_partner=target_name,
        allow_target_fallback=True,
    )
    return analyze_messages(messages, target_name)


def _js_messages(content: str, target_name: str) -> list:
    messages = []
    for matched in _JS_MSG_RE.finditer(content):
        msg_type = matched.group('type')
        raw_text = _unescape_js(matched.group('text'))
        if not _is_text_message(msg_type, None, '', raw_text):
            continue
        text = _extract_visible_text(raw_text)
        if not text:
            continue
        sender = _human_name(_unescape_js(matched.group('name')))
        is_send = matched.group('is_send')
        if not sender:
            if _is_self(is_send):
                sender = '我'
            elif target_name:
                sender = target_name
            else:
                continue
        messages.append({
            'timestamp': normalize_timestamp(matched.group('timestamp')),
            'sender': sender,
            'content': text,
        })
    return messages


def _json_value(obj: dict, *names):
    lowered = {str(key).lower(): value for key, value in obj.items()}
    for name in names:
        if name.lower() in lowered and _clean(lowered[name.lower()]) != '':
            return lowered[name.lower()]
    return ''


def _message_from_json_obj(obj: dict, target_name: str):
    if not isinstance(obj, dict):
        return None
    raw_text = _json_value(obj, 'text', 'content', 'str_content', 'StrContent', 'message', 'msg')
    if raw_text == '':
        return None
    msg_type = _json_value(obj, 'type', 'Type')
    type_name = _json_value(obj, 'type_name', 'typeName', '类型')
    subtype = _json_value(obj, 'sub_type', 'subtype', 'SubType')
    if not _is_text_message(msg_type, subtype, type_name, raw_text):
        return None
    text = _extract_visible_text(raw_text)
    if not text:
        return None
    sender = _human_name(_json_value(
        obj, 'displayname', 'display_name', 'sender', 'nickname', 'NickName', 'remark'
    ))
    is_send = _json_value(obj, 'is_send', 'is_sender', 'IsSender')
    if not sender:
        if is_send != '' and _is_self(is_send):
            sender = '我'
        elif is_send != '' and target_name:
            sender = target_name
        else:
            return None
    timestamp = _json_value(obj, 'str_time', 'StrTime', 'timestamp', 'create_time', 'CreateTime', 'time')
    return {
        'timestamp': normalize_timestamp(timestamp),
        'sender': sender,
        'content': text,
    }


def _json_messages(content: str, target_name: str) -> list:
    if not any(marker in content for marker in ('"text"', '"content"', '"str_content"', '"displayname"', '"is_send"')):
        return []
    decoder = json.JSONDecoder()
    messages = []
    index = 0
    length = len(content)
    while index < length:
        start = content.find('{', index)
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(content, start)
        except json.JSONDecodeError:
            index = start + 1
            continue
        index = end
        candidates = []
        if isinstance(obj, dict):
            candidates.append(obj)
            for value in obj.values():
                if isinstance(value, list):
                    candidates.extend(item for item in value if isinstance(item, dict))
        elif isinstance(obj, list):
            candidates.extend(item for item in obj if isinstance(item, dict))
        for candidate in candidates:
            message = _message_from_json_obj(candidate, target_name)
            if message:
                messages.append(message)
    return messages


class _ChatHTMLParser(HTMLParser):
    """从带 class 的消息块里取出发送者、时间和正文。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._stack = []
        self._skip = ''

    def handle_starttag(self, tag, attrs):
        if self._skip:
            return
        lowered = tag.lower()
        if lowered in ('script', 'style'):
            self._skip = lowered
            return
        if lowered == 'br' and self._stack:
            self._stack[-1]['text'].append('\n')
            return
        if lowered in ('br', 'img', 'hr', 'meta', 'link', 'input', 'source'):
            return
        classes = set()
        for key, value in attrs:
            if key and key.lower() == 'class' and value:
                classes.update(part.strip().lower() for part in value.split() if part.strip())
        self._stack.append({'classes': classes, 'text': []})

    def handle_endtag(self, tag):
        lowered = tag.lower()
        if self._skip:
            if lowered == self._skip:
                self._skip = ''
            return
        if lowered in ('br', 'img', 'hr', 'meta', 'link', 'input', 'source'):
            return
        if not self._stack:
            return
        frame = self._stack.pop()
        raw = ''.join(frame['text'])
        text = raw.strip()
        kind = _class_kind(frame['classes'])
        if kind and text:
            self.parts.append((kind, text))
        elif raw and self._stack:
            self._stack[-1]['text'].append(raw)

    def handle_data(self, data):
        if self._skip or not self._stack or not data:
            return
        self._stack[-1]['text'].append(data)


def _class_kind(classes: set) -> str:
    bases = set(classes)
    for token in classes:
        if '-' in token:
            bases.add(token.split('-')[-1])
    if bases & _SENDER_CLASS:
        return 'sender'
    if bases & _TIME_CLASS:
        return 'time'
    if bases & _CONTENT_CLASS:
        return 'content'
    return ''


def _messages_from_parts(parts) -> list:
    messages = []
    current = None

    def fresh():
        return {'timestamp': '', 'sender': '', 'content': ''}

    for kind, text in parts:
        text = unescape(text).strip()
        if not text:
            continue
        if kind in ('sender', 'time'):
            if current and current['content'] and (
                (kind == 'sender' and current['sender'])
                or (kind == 'time' and current['timestamp'])
                or (current['sender'] and current['timestamp'])
            ):
                messages.append(current)
                current = fresh()
            if current is None:
                current = fresh()
            if kind == 'sender' and not current['sender']:
                current['sender'] = text
            elif kind == 'time' and not current['timestamp']:
                current['timestamp'] = normalize_timestamp(text)
            elif kind == 'sender':
                if current.get('content') or current.get('sender') or current.get('timestamp'):
                    messages.append(current)
                current = fresh()
                current['sender'] = text
            else:
                if current.get('content') or current.get('sender') or current.get('timestamp'):
                    messages.append(current)
                current = fresh()
                current['timestamp'] = normalize_timestamp(text)
        else:
            if current is None:
                current = fresh()
            if current['content']:
                current['content'] += '\n' + text
            else:
                current['content'] = text
    if current and current.get('content'):
        messages.append(current)
    return [msg for msg in messages if msg.get('content')]


def _html_to_plaintext(content: str) -> str:
    without = re.sub(r'<script\b[^>]*>.*?</script>', '\n', content, flags=re.IGNORECASE | re.DOTALL)
    without = re.sub(r'<style\b[^>]*>.*?</style>', '\n', without, flags=re.IGNORECASE | re.DOTALL)
    without = re.sub(r'<br\s*/?>', '\n', without, flags=re.IGNORECASE)
    without = re.sub(r'<[^>]+>', '\n', without)
    without = unescape(without)
    return re.sub(r'\n{3,}', '\n\n', without)


def parse_wechatmsg_html(file_path: str, target_name: str) -> dict:
    """解析 WeChatMsg 的 HTML 导出。

    依次尝试：页面里的 JS 消息对象、嵌入的 JSON、带 class 的消息块，
    最后把标签剥掉后按 txt 的时间戳行解析。
    """
    content = _read_text(file_path)
    messages = _js_messages(content, target_name)
    if not messages:
        messages = _json_messages(content, target_name)
    if not messages:
        parser = _ChatHTMLParser()
        try:
            parser.feed(content)
            parser.close()
        except Exception:
            parser.parts = []
        block_messages = _messages_from_parts(parser.parts)
        if any(msg.get('sender') for msg in block_messages):
            messages = block_messages
    if not messages:
        messages = _parse_txt_lines(_html_to_plaintext(content).splitlines(keepends=True))
    if not messages:
        print(
            '警告：未能从 HTML 中解析出聊天消息。'
            '请确认这是 WeChatMsg 导出的 HTML，或改用 txt/csv。',
            file=sys.stderr,
        )
    return analyze_messages(messages, target_name)


def _sqlite_connect(file_path: str):
    uri = Path(file_path).resolve().as_uri() + '?mode=ro'
    try:
        return sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise WeChatParseError(_DB_UNREADABLE) from exc


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table_names(conn) -> list:
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    except sqlite3.Error as exc:
        raise WeChatParseError(_DB_UNREADABLE) from exc
    return [row[0] for row in rows if row and row[0]]


def _find_table(names, candidates) -> Optional[str]:
    lookup = {name.lower(): name for name in names}
    for candidate in candidates:
        found = lookup.get(candidate.lower())
        if found:
            return found
    return None


def _table_columns(conn, table: str) -> list:
    try:
        info = conn.execute(f'PRAGMA table_info({_quote_ident(table)})').fetchall()
    except sqlite3.Error as exc:
        raise WeChatParseError(_DB_UNREADABLE) from exc
    return [row[1] for row in info if row and row[1]]


def _load_contacts(conn, tables) -> dict:
    table = _find_table(tables, ('Contact', 'Contacts', 'contact'))
    if not table:
        return {}
    columns = {name.lower(): name for name in _table_columns(conn, table)}
    user_col = columns.get('username') or columns.get('usrname') or columns.get('wxid')
    if not user_col:
        return {}
    nick_col = columns.get('nickname')
    remark_col = columns.get('remark')
    selected = [_quote_ident(user_col)]
    if remark_col:
        selected.append(_quote_ident(remark_col))
    if nick_col:
        selected.append(_quote_ident(nick_col))
    try:
        queried = conn.execute(
            f'SELECT {", ".join(selected)} FROM {_quote_ident(table)}'
        ).fetchall()
    except sqlite3.Error as exc:
        raise WeChatParseError(_DB_UNREADABLE) from exc

    mapping = {}
    for record in queried:
        username = _clean(record[0])
        if not username:
            continue
        remark = _clean(record[1]) if remark_col else ''
        nick_index = 1 + (1 if remark_col else 0)
        nickname = _clean(record[nick_index]) if nick_col else ''
        display = _human_name(remark) or _human_name(nickname)
        if display:
            mapping[username] = display
    return mapping


def parse_pywxdump(file_path: str, target_name: str) -> dict:
    """读取 PyWxDump 解密后的 MSG 表。

    文件仍加密、不是数据库，或没有可识别的消息表时抛出 WeChatParseError，
    由命令行以非 0 状态退出，而不是打印 N/A。
    """
    conn = _sqlite_connect(file_path)
    try:
        tables = _table_names(conn)
        msg_table = _find_table(tables, ('MSG', 'Message', 'msg'))
        if not msg_table:
            raise WeChatParseError(_DB_NO_TABLE)

        columns = _table_columns(conn, msg_table)
        if not columns:
            raise WeChatParseError(_DB_NO_CONTENT)
        lowered = {name.lower() for name in columns}
        if not (lowered & _CONTENT_HEADERS):
            raise WeChatParseError(_DB_NO_CONTENT)

        col_map = {name.lower(): name for name in columns}
        order = ''
        if 'createtime' in col_map:
            order = f' ORDER BY {_quote_ident(col_map["createtime"])} ASC'
        elif 'strtime' in col_map:
            order = f' ORDER BY {_quote_ident(col_map["strtime"])} ASC'
        try:
            conn.row_factory = sqlite3.Row
            queried = conn.execute(
                f'SELECT * FROM {_quote_ident(msg_table)}{order}'
            ).fetchall()
        except sqlite3.Error as exc:
            raise WeChatParseError(_DB_UNREADABLE) from exc

        rows = [_canonicalize_row(dict(record)) for record in queried]
        contact_map = _load_contacts(conn, tables)
    finally:
        conn.close()

    talkers = {_clean(row.get('talker')) for row in rows if _clean(row.get('talker'))}
    unique_partner = ''
    allow_target_fallback = False
    if len(talkers) == 1:
        only = next(iter(talkers))
        unique_partner = contact_map.get(only, '')
        if not unique_partner:
            allow_target_fallback = True
            unique_partner = target_name
    elif len(talkers) == 0:
        allow_target_fallback = True
        unique_partner = target_name

    messages = _messages_from_rows(
        rows,
        target_name,
        contact_map=contact_map,
        unique_partner=unique_partner,
        allow_target_fallback=allow_target_fallback,
    )
    return analyze_messages(messages, target_name)


def parse_liuhen_json(file_path: str, target_name: str) -> dict:
    """解析留痕导出的 JSON 格式"""
    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    messages = []
    # 留痕格式可能有多种结构，尝试常见的
    msg_list = data if isinstance(data, list) else data.get('messages', data.get('data', []))

    for msg in msg_list:
        messages.append({
            'timestamp': msg.get('time', msg.get('timestamp', '')),
            'sender': msg.get('sender', msg.get('nickname', msg.get('from', ''))),
            'content': msg.get('content', msg.get('message', msg.get('text', '')))
        })

    return analyze_messages(messages, target_name)


def parse_plaintext(file_path: str, target_name: str) -> dict:
    """解析纯文本粘贴的聊天记录"""
    with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
        content = f.read()

    return {
        'raw_text': content,
        'target_name': target_name,
        'format': 'plaintext',
        'message_count': 0,
        'analysis': {
            'note': '纯文本格式，需要人工辅助分析'
        }
    }


def analyze_messages(messages: list, target_name: str) -> dict:
    """分析消息列表，提取关键特征"""
    target_msgs = [m for m in messages if target_name in m.get('sender', '')]
    user_msgs = [m for m in messages if target_name not in m.get('sender', '')]

    # 提取口头禅（高频词分析）
    all_target_text = ' '.join([m['content'] for m in target_msgs if m.get('content')])

    # 提取语气词
    particles = re.findall(r'[哈嗯哦噢嘿唉呜啊呀吧嘛呢吗么]+', all_target_text)
    particle_freq = {}
    for p in particles:
        particle_freq[p] = particle_freq.get(p, 0) + 1
    top_particles = sorted(particle_freq.items(), key=lambda x: -x[1])[:10]

    # 提取 emoji
    emoji_pattern = re.compile(
        r'[\U0001F600-\U0001F64F\U0001F300-\U0001F5FF'
        r'\U0001F680-\U0001F6FF\U0001F1E0-\U0001F1FF'
        r'\U00002702-\U000027B0\U0000FE00-\U0000FE0F'
        r'\U0001F900-\U0001F9FF]+', re.UNICODE
    )
    emojis = emoji_pattern.findall(all_target_text)
    emoji_freq = {}
    for e in emojis:
        emoji_freq[e] = emoji_freq.get(e, 0) + 1
    top_emojis = sorted(emoji_freq.items(), key=lambda x: -x[1])[:10]

    # 消息长度统计
    msg_lengths = [len(m['content']) for m in target_msgs if m.get('content')]
    avg_length = sum(msg_lengths) / len(msg_lengths) if msg_lengths else 0

    # 标点习惯
    punctuation_counts = {
        '句号': all_target_text.count('。'),
        '感叹号': all_target_text.count('！') + all_target_text.count('!'),
        '问号': all_target_text.count('？') + all_target_text.count('?'),
        '省略号': all_target_text.count('...') + all_target_text.count('…'),
        '波浪号': all_target_text.count('～') + all_target_text.count('~'),
    }

    return {
        'target_name': target_name,
        'total_messages': len(messages),
        'target_messages': len(target_msgs),
        'user_messages': len(user_msgs),
        'analysis': {
            'top_particles': top_particles,
            'top_emojis': top_emojis,
            'avg_message_length': round(avg_length, 1),
            'punctuation_habits': punctuation_counts,
            'message_style': 'short_burst' if avg_length < 20 else 'long_form',
        },
        'sample_messages': [m['content'] for m in target_msgs[:50] if m.get('content')],
        'messages': messages,
    }


PARSERS = {
    'wechatmsg_txt': parse_wechatmsg_txt,
    'wechatmsg_csv': parse_wechatmsg_csv,
    'wechatmsg_html': parse_wechatmsg_html,
    'liuhen': parse_liuhen_json,
    'pywxdump': parse_pywxdump,
    'plaintext': parse_plaintext,
}


def main():
    parser = argparse.ArgumentParser(description='微信聊天记录解析器')
    parser.add_argument('--file', required=True, help='输入文件路径')
    parser.add_argument('--target', required=True, help='前任的名字/昵称')
    parser.add_argument('--output', required=True, help='输出文件路径')
    parser.add_argument(
        '--format',
        default='auto',
        help='文件格式 (auto/wechatmsg_txt/wechatmsg_csv/wechatmsg_html/liuhen/pywxdump/plaintext)',
    )

    args = parser.parse_args()

    if not os.path.exists(args.file):
        print(f"错误：文件不存在 {args.file}", file=sys.stderr)
        sys.exit(1)

    fmt = args.format
    if fmt == 'auto':
        fmt = detect_format(args.file)
        print(f"自动检测格式：{fmt}")

    parse_func = PARSERS.get(fmt, parse_plaintext)
    try:
        result = parse_func(args.file, args.target)
    except WeChatParseError as exc:
        print(f'错误：{exc}', file=sys.stderr)
        sys.exit(1)

    # 输出分析结果
    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)

    with open(args.output, 'w', encoding='utf-8') as f:
        f.write(f"# 微信聊天记录分析 — {args.target}\n\n")
        f.write(f"来源文件：{args.file}\n")
        f.write(f"检测格式：{fmt}\n")
        f.write(f"总消息数：{result.get('total_messages', 'N/A')}\n")
        f.write(f"ta的消息数：{result.get('target_messages', 'N/A')}\n\n")

        analysis = result.get('analysis', {})

        if analysis.get('top_particles'):
            f.write("## 高频语气词\n")
            for word, count in analysis['top_particles']:
                f.write(f"- {word}: {count}次\n")
            f.write("\n")

        if analysis.get('top_emojis'):
            f.write("## 高频 Emoji\n")
            for emoji, count in analysis['top_emojis']:
                f.write(f"- {emoji}: {count}次\n")
            f.write("\n")

        if analysis.get('punctuation_habits'):
            f.write("## 标点习惯\n")
            for punct, count in analysis['punctuation_habits'].items():
                f.write(f"- {punct}: {count}次\n")
            f.write("\n")

        f.write(f"## 消息风格\n")
        f.write(f"- 平均消息长度：{analysis.get('avg_message_length', 'N/A')} 字\n")
        f.write(f"- 风格：{'短句连发型' if analysis.get('message_style') == 'short_burst' else '长段落型'}\n\n")

        if result.get('sample_messages'):
            f.write("## 消息样本（前50条）\n")
            for i, msg in enumerate(result['sample_messages'], 1):
                f.write(f"{i}. {msg}\n")

    print(f"分析完成，结果已写入 {args.output}")


if __name__ == '__main__':
    main()
