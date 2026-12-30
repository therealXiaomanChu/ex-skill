"""Local, optional answers to the existing Skill's three intake questions."""

from dataclasses import dataclass
import re

from .core import Draft, MAX_PROFILE, _text
from .errors import ExSkillError
from .sources import MAX_CHARS

_SOURCE_TYPES = ("wechat", "qq", "notes", "paste", "social", "photo", "pdf")
_UNKNOWN = "[待补充]"


def _slug_seed(name):
    if re.search(r"[\u3400-\u9fff]", name):
        try:
            from pypinyin import lazy_pinyin
        except ImportError:
            return name  # Chinese directory names also work without extra packages.
        return "".join(lazy_pinyin(name))
    return name


@dataclass(frozen=True, repr=False)
class ProfileDetails:
    """The complete allowlist of optional metadata. Never contains an import body."""

    background: str
    impression: str
    sources: tuple

    def __post_init__(self):
        for value, label in ((self.background, "基本信息"), (self.impression, "性格印象")):
            if value != "":
                _text(value, label, 2000)
        if not isinstance(self.sources, tuple) or any(s not in _SOURCE_TYPES for s in self.sources):
            raise ExSkillError("资料来源仅可填写支持的类型。")


@dataclass(frozen=True, repr=False)
class Intake:
    name: str
    slug: str
    details: ProfileDetails
    material: str

    @classmethod
    def from_data(cls, data):
        if not isinstance(data, dict):
            raise ExSkillError("请填写联系人资料。")
        name = _text(data.get("name"), "昵称", 100, single_line=True)
        slug = data.get("slug", "")
        if not isinstance(slug, str):
            raise ExSkillError("请使用文本代号。")
        sources = data.get("sources", [])
        if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
            raise ExSkillError("资料来源必须是类型列表。")
        details = ProfileDetails(data.get("background", ""), data.get("impression", ""),
                                 tuple(dict.fromkeys(sources)))
        material = data.get("material", "")
        parts = []
        if details.background:
            parts.append(f"基本信息\n{details.background}")
        if details.impression:
            parts.append(f"性格印象（用户描述）\n{details.impression}")
        if material != "":
            _text(material, "资料", MAX_CHARS)
            parts.append(f"导入资料\n{material}" if parts else material)
        combined = "\n\n".join(parts)
        if combined:
            _text(combined, "合并后的资料", MAX_CHARS)
        return cls(name, slug, details, combined)

    def preview(self, store):
        if self.slug:
            store.check_new(self.slug)
            slug = self.slug
        else:
            slug = store.suggest_slug(_slug_seed(self.name))
        # Use the builder headings, but never infer events or paste a transcript into an archive.
        memory = (f"# {self.name} — Relationship Memory\n\n"
                  f"## 关系概览\n{self.details.background or _UNKNOWN}\n\n"
                  f"## 共同记忆\n{_UNKNOWN}\n\n## Correction 记录\n")
        persona = (f"# {self.name} — Persona\n\n"
                   "## Layer 0：硬规则\n仅依据已有资料模拟，未知内容保持未知。\n\n"
                   f"## Layer 1：身份\n- 昵称：{self.name}\n\n"
                   f"## Layer 2：说话风格\n{_UNKNOWN}\n\n"
                   f"## Layer 3：情感模式\n{_UNKNOWN}\n\n"
                   f"## Layer 4：关系行为\n{_UNKNOWN}\n\n"
                   f"## 性格印象（用户描述）\n{self.details.impression or _UNKNOWN}")
        return {"name": self.name, "slug": slug, "material": self.material,
                "memory": memory, "persona": persona}

    def save(self, store, draft, *, confirmed=False, created_at=None):
        if not self.slug:
            raise ExSkillError("请先确认档案代号。")
        if not isinstance(draft, Draft):
            raise ExSkillError("请先核对档案草稿。")
        _text(draft.memory, "关系记忆", MAX_PROFILE // 2)
        _text(draft.persona, "人物画像", MAX_PROFILE // 2)
        return draft.save(store, self.slug, self.name, confirmed=confirmed,
                          details=self.details, created_at=created_at)
