"""Per-contact wallpapers. Load only the current chat's image, never the contact list."""

import base64
import binascii
from io import BytesIO

from .errors import ExSkillError
from .web_contacts import ContactFiles


_PREFIX = "data:image/jpeg;base64,"
_LIMIT = 3 * 1024 * 1024
_FILES = ContactFiles("background", "聊天背景", ".jpg", _LIMIT)
_INVALID = "请使用不超过 3 MiB、宽高均在 1 至 1920 像素之间的 JPEG 聊天背景。"


def _jpeg(raw, *, normalize):
    if not 0 < len(raw) <= _LIMIT or not raw.endswith(b"\xff\xd9"):
        raise ExSkillError(_INVALID)
    try:
        from PIL import Image
    except ImportError:
        raise ExSkillError("聊天背景功能需要安装 Pillow。") from None
    try:
        with Image.open(BytesIO(raw), formats=("JPEG",)) as image:
            if image.format != "JPEG" or not all(1 <= edge <= 1920 for edge in image.size):
                raise ValueError
            image.load()
            if not normalize:
                return raw
            # Retain pixels only. Never copy the original photo's GPS, EXIF or comments.
            with image.convert("RGB") as pixels:
                pixels.info.clear()
                for quality in (88, 72):
                    with BytesIO() as result:
                        pixels.save(result, format="JPEG", quality=quality)
                        if result.tell() <= _LIMIT:
                            return result.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError,
            TypeError, LookupError, OverflowError):
        raise ExSkillError(_INVALID) from None
    raise ExSkillError(_INVALID)


def _url(raw):
    return _PREFIX + base64.b64encode(raw).decode("ascii")


def get_background(store, slug):
    raw = _FILES.read(store, slug)
    return "" if raw is None else _url(_jpeg(raw, normalize=False))


def save_background(store, slug, value):
    if not isinstance(value, str):
        raise ExSkillError("请提供聊天背景，恢复白底请传入空字符串。")
    if value == "":
        _FILES.write(store, slug, b"")
        return ""
    if not value.startswith(_PREFIX) or len(value) > len(_PREFIX) + 4 * ((_LIMIT + 2) // 3):
        raise ExSkillError(_INVALID)
    try:
        raw = base64.b64decode(value[len(_PREFIX):], validate=True)
    except (ValueError, binascii.Error):
        raise ExSkillError(_INVALID) from None
    clean = _jpeg(raw, normalize=True)
    _FILES.write(store, slug, clean)
    return _url(clean)
