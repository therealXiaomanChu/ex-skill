"""Local photo timestamps and bounded, text-only PDF imports."""

from datetime import datetime
from io import BytesIO
import os
import re
import subprocess
import sys
from threading import BoundedSemaphore

if __name__ != "__main__":
    from ._legacy import photo_analyzer
    from .core import _text
    from .errors import ExSkillError
    from .sources import MAX_CHARS, MAX_FILE_BYTES


_PDF_SLOT = BoundedSemaphore(1)
_PDF_PAGES = 50
_PDF_TIMEOUT = 8
_PDF_ERROR = "无法读取 PDF 文字。请使用未加密的文字版 PDF，或直接粘贴片段。"


def photo_time(raw, suffix):
    loaded = photo_analyzer._load_pillow()
    if loaded is None:
        raise ExSkillError("读取照片需要 Pillow，也可手动填写拍摄时间。")
    image, _, _ = loaded
    formats = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
    try:
        with image.open(BytesIO(raw), formats=[formats[suffix]]) as photo:
            if photo.width * photo.height > 32_000_000:
                raise ExSkillError("照片超过 3200 万像素，请手动填写拍摄时间。")
            # Do not build a full photo report or fall back to the modification time.
            exif = photo_analyzer._read_exif_raw(photo) or {}
            value = photo_analyzer._as_text(exif.get(36867, ""))  # DateTimeOriginal
            if not re.fullmatch(r"[0-9]{4}:[0-9]{2}:[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", value):
                raise ValueError
            taken = datetime.strptime(value, "%Y:%m:%d %H:%M:%S")
    except ExSkillError:
        raise
    except Exception:
        raise ExSkillError("照片缺少有效的原始拍摄时间，请手动填写。") from None
    return f"照片拍摄时间：{taken.isoformat(sep=' ')}"


def pdf_text(raw):
    """Only bytes on stdin and bounded UTF-8 text on stdout. No document path."""
    if (not raw.startswith(b"%PDF-") or len(raw) > MAX_FILE_BYTES
            or getattr(sys, "frozen", False)):
        raise ExSkillError(_PDF_ERROR)
    if not _PDF_SLOT.acquire(blocking=False):
        raise ExSkillError("正在读取另一份 PDF，请稍后再试。")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", __file__, str(MAX_CHARS)],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=_PDF_TIMEOUT,
            env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
        )
    except subprocess.TimeoutExpired:
        raise ExSkillError("读取 PDF 超时，请改为粘贴片段。") from None
    except (OSError, subprocess.SubprocessError):
        raise ExSkillError(_PDF_ERROR) from None
    finally:
        _PDF_SLOT.release()
    if result.returncode == 2:
        raise ExSkillError(f"PDF 超过 {_PDF_PAGES} 页，请先节选或直接粘贴片段。")
    if result.returncode == 3:
        raise ExSkillError(f"PDF 文字超过 {MAX_CHARS} 个字符，请先节选或粘贴片段。")
    if result.returncode or not result.stdout:
        raise ExSkillError(_PDF_ERROR)
    return _text(result.stdout.decode("utf-8"), "PDF 文字", MAX_CHARS)


def _no_external_actions(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.system", "os.startfile",
                         "os.posix_spawn", "os.spawn")):
        raise PermissionError


def _pdf_worker(limit):
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
        resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    sys.addaudithook(_no_external_actions)
    from pypdf import PdfReader, filters

    for key in ("ZLIB_MAX_OUTPUT_LENGTH", "LZW_MAX_OUTPUT_LENGTH", "RUN_LENGTH_MAX_OUTPUT_LENGTH",
                "MAX_ARRAY_BASED_STREAM_OUTPUT_LENGTH", "MAX_DECLARED_STREAM_LENGTH"):
        if hasattr(filters, key):
            setattr(filters, key, min(getattr(filters, key), 16 * 1024**2))
    reader = PdfReader(BytesIO(sys.stdin.buffer.read()), strict=True)
    if reader.is_encrypted:
        return 1
    root = reader.trailer["/Root"]
    if "/AA" in root or "/OpenAction" in root:
        return 1
    if "/Names" in root and ("/JavaScript" in root["/Names"] or "/EmbeddedFiles" in root["/Names"]):
        return 1
    if int(root["/Pages"]["/Count"]) > _PDF_PAGES:
        return 2
    parts = []
    for number, page in enumerate(reader.pages, 1):
        if number > _PDF_PAGES:
            return 2
        if "/AA" in page:
            return 1
        text = (page.extract_text() or "").strip()
        if text:
            limit -= len(text) + (2 if parts else 0)
            if limit < 0:
                return 3
            parts.append(text)
    if not parts:
        return 1
    sys.stdout.buffer.write("\n\n".join(parts).encode("utf-8"))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(_pdf_worker(int(sys.argv[1])))
    except Exception:
        raise SystemExit(1)
