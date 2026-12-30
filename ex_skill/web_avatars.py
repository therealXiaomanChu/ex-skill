"""Local UI avatars, deliberately separate from Skill archives and model input."""

import base64
import binascii
from io import BytesIO

from .errors import ExSkillError
from .web_contacts import ContactFiles
from .web_people import attach_people


_PREFIX = "data:image/jpeg;base64,"
_MAX_BYTES = 256 * 1024
_INVALID = "请选择裁剪为 256 × 256 的 JPEG 头像，文件不能超过 256 KiB。"
_AVATARS = ContactFiles("avatar", "头像", ".jpg", _MAX_BYTES)


def _url(raw):
    return _PREFIX + base64.b64encode(raw).decode("ascii")


def _jpeg(raw, *, normalize):
    if not raw or len(raw) > _MAX_BYTES or not raw.endswith(b"\xff\xd9"):
        raise ExSkillError(_INVALID)
    try:
        from PIL import Image
    except ImportError:
        raise ExSkillError("头像功能需要安装 Pillow。") from None
    try:
        with Image.open(BytesIO(raw), formats=("JPEG",)) as image:
            if image.size != (256, 256) or image.format != "JPEG":
                raise ValueError
            image.load()
            if not normalize:
                return raw
            # Only decoded pixels survive. Do not carry EXIF, comments or ICC profiles.
            with image.convert("RGB") as pixels, BytesIO() as output:
                pixels.info.clear()
                pixels.save(output, format="JPEG", quality=90)
                return output.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError,
            TypeError, LookupError, OverflowError):
        raise ExSkillError(_INVALID) from None


def _decode(value):
    if not value.startswith(_PREFIX) or len(value) > len(_PREFIX) + 4 * ((_MAX_BYTES + 2) // 3):
        raise ExSkillError(_INVALID)
    try:
        raw = base64.b64decode(value[len(_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        raise ExSkillError(_INVALID) from None
    return _jpeg(raw, normalize=True)


def profiles_with_avatars(store, warnings=None):
    profiles = store.list()
    warnings = [] if warnings is None else warnings
    try:
        attach_people(store, profiles, warnings)
    except (ExSkillError, OSError):
        warnings.append("本机通讯录暂不可用，请检查 .ex-skill-people 目录。")
    _AVATARS.attach(store, profiles, lambda raw: _url(_jpeg(raw, normalize=False)))
    return profiles


def save_avatar(store, slug, value):
    raw = _decode(value) if value else b""
    _AVATARS.write(store, slug, raw)
    return _url(raw) if raw else ""
