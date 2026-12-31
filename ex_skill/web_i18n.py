"""Translate Web diagnostics and new templates only. Existing content stays verbatim."""

import json
from pathlib import Path
import re

from .core import _text
from .sources import MAX_CHARS


# Columns are Traditional Chinese, English, and Japanese. The original text is
# the default, so existing API clients and the CLI keep their current behavior.
_INDEX = {"zh-TW": 0, "en": 1, "ja": 2}
_MESSAGES = json.loads(Path(__file__).with_name("web_messages.json").read_text(encoding="utf-8"))
_FALLBACK = "请求未完成，请检查输入和本地档案。"
_PARAMETERS = {
    "field": r"昵称|资料|基本信息|性格印象|合并后的资料|关系记忆|人物画像|人物性格|模型输出|消息|模型回复|PDF 文字",
    "setting": r"头像|聊天背景|备注|聊天隐藏状态",
    "filename": r"memory\.md|persona\.md|SKILL\.md|meta\.json|contact_[a-f0-9]{24}\.json",
    "tool": r"[a-z_]{1,48}",
    "count": r"[0-9]{1,9}",
}


def _pattern(source):
    # Only predefined fields, filenames and numbers can appear in diagnostics.
    pattern = re.escape(source)
    for key, allowed in _PARAMETERS.items():
        pattern = pattern.replace(re.escape("{" + key + "}"), f"(?P<{key}>{allowed})")
    return re.compile(pattern)


_PATTERNS = [(_pattern(key), row) for key, row in _MESSAGES.items() if "{" in key]


def translate(text, locale):
    """Translate a server diagnostic, never raw imported text or a model reply."""
    if locale not in _INDEX:
        return text
    index = _INDEX[locale]
    if text in _MESSAGES:
        return _MESSAGES[text][index]
    for pattern, row in _PATTERNS:
        match = pattern.fullmatch(text)
        if match:
            fields = match.groupdict()
            for key in ("field", "setting"):
                if key in fields:
                    fields[key] = _MESSAGES[fields[key]][index]
            return row[index].format(**fields)
    return _MESSAGES[_FALLBACK][index]


def localize_intake(result, locale, data):
    """Build a fresh review from inputs already validated by Intake.from_data."""
    if locale not in _INDEX:
        return result

    def label(key):
        return _MESSAGES[key][_INDEX[locale]]

    name = result["name"]
    background = data.get("background", "")
    impression = data.get("impression", "")
    imported = data.get("material", "")

    # Do not search and replace in the rendered preview. A user's text can
    # contain headings, placeholders or even an entire copy of this template.
    parts = []
    if background:
        parts.append(f"{label('基本信息')}\n{background}")
    if impression:
        parts.append(f"{label('性格印象（用户描述）')}\n{impression}")
    if imported:
        parts.append(f"{label('导入资料')}\n{imported}" if parts else imported)
    material = "\n\n".join(parts)
    if material:
        _text(material, "合并后的资料", MAX_CHARS)

    unknown = label("[待补充]")
    memory = (f"# {name} — {label('关系记忆')}\n\n"
              f"## {label('关系概览')}\n{background or unknown}\n\n"
              f"## {label('共同记忆')}\n{unknown}\n\n## {label('Correction 记录')}\n")
    persona = (f"# {name} — {label('人物性格')}\n\n"
               f"## {label('Layer 0：硬规则')}\n{label('仅依据已有资料模拟，未知内容保持未知。')}\n\n"
               f"## {label('Layer 1：身份')}\n- {label('昵称：')}{name}\n\n"
               f"## {label('Layer 2：说话风格')}\n{unknown}\n\n"
               f"## {label('Layer 3：情感模式')}\n{unknown}\n\n"
               f"## {label('Layer 4：关系行为')}\n{unknown}\n\n"
               f"## {label('性格印象（用户描述）')}\n{impression or unknown}")
    return dict(result, memory=memory, persona=persona, material=material)
