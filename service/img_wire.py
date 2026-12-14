from __future__ import annotations

import io
import logging
import os
import threading
from typing import Any

from PIL import Image, ImageOps

log = logging.getLogger("of-relay")

TRANSCODE_CONTENT_TYPES = frozenset({"image/jpeg", "image/jpg", "image/png", "image/webp"})
MAX_TRANSCODE_BYTES = 8 * 1024 * 1024
MIN_TRANSCODE_BYTES = 256
DEFAULT_WEBP_QUALITY = 78
ALLOWED_WIDTHS = (48, 64, 96, 120, 160, 240, 320, 360, 480, 720, 960)
ALLOWED_FITS = frozenset({"contain", "cover"})
MAX_CONCURRENT_TRANSCODES = max(2, min(4, (os.cpu_count() or 2) // 2))
_TRANSCODE_WAIT_S = 1.5

_TRANSCODE_SEM = threading.BoundedSemaphore(MAX_CONCURRENT_TRANSCODES)


def is_enabled() -> bool:
    return os.environ.get("IMG_RESIZE_DISABLED", "").strip().lower() not in ("1", "true", "yes", "on")


def base_content_type(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def is_transcodable(content_type: str | None) -> bool:
    return base_content_type(content_type) in TRANSCODE_CONTENT_TYPES


def accepts_webp(accept_header: str | None) -> bool:
    if not accept_header:
        return False
    for part in accept_header.split(","):
        pieces = [p.strip().lower() for p in part.split(";")]
        if not pieces or pieces[0] != "image/webp":
            continue
        q = 1.0
        for param in pieces[1:]:
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        if q > 0.0:
            return True
    return False


def parse_width(w: int | None) -> int | None:
    if not isinstance(w, int) or isinstance(w, bool) or w <= 0 or w > ALLOWED_WIDTHS[-1]:
        return None
    for bucket in ALLOWED_WIDTHS:
        if w <= bucket:
            return bucket
    return ALLOWED_WIDTHS[-1]


def parse_width_param(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        v = int(raw)
    except ValueError:
        return None
    return parse_width(v) if 16 <= v <= 2048 else None


def parse_fit_param(raw: str | None) -> str | None:
    if not raw:
        return None
    v = raw.strip().lower()
    return v if v in ALLOWED_FITS else None


def sniff_content_type(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def transcode_webp_bounded(
    raw: bytes,
    content_type: str | None,
    *,
    width: int | None = None,
    fit: str | None = None,
    quality: int = DEFAULT_WEBP_QUALITY,
) -> tuple[tuple[bytes, str] | None, bool]:
    if not is_transcodable(content_type):
        return None, False
    if not (MIN_TRANSCODE_BYTES <= len(raw) <= MAX_TRANSCODE_BYTES):
        return None, False
    if not _TRANSCODE_SEM.acquire(timeout=_TRANSCODE_WAIT_S):
        log.warning("img_resize fallback reason=busy width=%s bytes=%d", width, len(raw))
        return None, True
    shrunk = False
    try:
        with Image.open(io.BytesIO(raw)) as img:
            if getattr(img, "is_animated", False):
                return None, False
            if width is not None and img.format == "JPEG":
                img.draft("RGB", (width * 2, width * 2))
            img = ImageOps.exif_transpose(img)
            orig_w, orig_h = img.size
            if width is not None:
                if fit == "cover":
                    side = min(width, img.width, img.height)
                    if img.width > side or img.height > side:
                        img = ImageOps.fit(img, (side, side), Image.Resampling.LANCZOS)
                elif fit == "contain":
                    if img.width > width or img.height > width:
                        img.thumbnail((width, width), Image.Resampling.LANCZOS)
                elif img.width > width:
                    img.thumbnail((width, max(width * 4, img.height)), Image.Resampling.LANCZOS)
            shrunk = img.width < orig_w or img.height < orig_h
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            target_mode = "RGBA" if has_alpha else "RGB"
            if img.mode != target_mode:
                img = img.convert(target_mode)
            out = io.BytesIO()
            img.save(out, format="WEBP", quality=quality, method=2 if width is not None and width <= 480 else 4)
            data = out.getvalue()
    except Exception as e:  # noqa: BLE001
        log.warning("img_resize error width=%s bytes=%d err=%s", width, len(raw), type(e).__name__)
        return None, False
    finally:
        _TRANSCODE_SEM.release()
    if not data or (not shrunk and len(data) >= len(raw)):
        return None, False
    return (data, "image/webp"), False


def transcode_webp(
    raw: bytes,
    content_type: str | None,
    *,
    width: int | None = None,
    fit: str | None = None,
    quality: int = DEFAULT_WEBP_QUALITY,
) -> tuple[bytes, str] | None:
    out, _ = transcode_webp_bounded(raw, content_type, width=width, fit=fit, quality=quality)
    return out


def variant_suffix(width: int | None, fit: str | None = None) -> str:
    if width is None:
        return ".webp"
    if fit == "cover":
        return f".w{width}c.webp"
    if fit == "contain":
        return f".w{width}k.webp"
    return f".w{width}.webp"


def is_cache_marker_empty(path: Any) -> bool:
    try:
        return path.stat().st_size == 0
    except OSError:
        return False
