# -*- coding: utf-8 -*-
"""Pure content classification (PRD section 6). No IO, never raises.

``classify`` maps already-fetched bytes to ``(type, ext)`` through a strict layered chain:
Content-Type header -> URL extension -> magic-byte sniff -> ``other``. The header is
primary and beats a lying URL extension (A11). ``filetype`` cannot sniff HTML/text, so a
generic-header HTML page with no ``.html`` extension falls to ``other`` (the LLM pass
rescues it later) -- this is intended, not a bug.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

import filetype

logger = logging.getLogger(__name__)

ContentType = Literal["html", "image", "video", "pdf", "other"]

# --- Single sources of truth for the MIME/extension maps (DRY) --------------------------

# Media types whose (type, ext) are fixed regardless of subtype.
_EXACT_MIME: dict[str, tuple[str, str]] = {
    "text/html": ("html", ".html"),
    "application/xhtml+xml": ("html", ".html"),
    "application/pdf": ("pdf", ".pdf"),
}

# image/<sub> and video/<sub> subtype -> ext maps (with a per-family default).
_IMAGE_SUBTYPE_EXT: dict[str, str] = {
    "png": ".png",
    "jpeg": ".jpg",
    "gif": ".gif",
    "webp": ".webp",
    "svg+xml": ".svg",
}
_IMAGE_DEFAULT_EXT = ".img"

_VIDEO_SUBTYPE_EXT: dict[str, str] = {
    "mp4": ".mp4",
    "webm": ".webm",
}
_VIDEO_DEFAULT_EXT = ".video"

# URL-suffix -> type map (the returned ext is the url's own suffix, verbatim).
_EXT_TO_TYPE: dict[str, str] = {
    ".html": "html",
    ".htm": "html",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".svg": "image",
    ".mp4": "video",
    ".webm": "video",
    ".mov": "video",
    ".avi": "video",
    ".pdf": "pdf",
}

# Generic/uninformative header media types that should defer to the URL extension / sniff.
_GENERIC_MEDIA_TYPES = frozenset(
    {"application/octet-stream", "application/x-unknown"}
)


def _header_media_type(headers: Mapping[str, str]) -> str | None:
    """The Content-Type media type, lowercased with params stripped, or None if absent."""
    for name, value in headers.items():
        if name.lower() == "content-type":
            if value is None:
                return None
            return value.split(";", 1)[0].strip().lower()
    return None


def _from_header(media_type: str) -> tuple[str, str] | None:
    """Map a media type to (type, ext), or None if it is generic/unrecognized."""
    if not media_type or media_type in _GENERIC_MEDIA_TYPES:
        return None
    if media_type in _EXACT_MIME:
        return _EXACT_MIME[media_type]
    if media_type.startswith("image/"):
        subtype = media_type.split("/", 1)[1]
        return ("image", _IMAGE_SUBTYPE_EXT.get(subtype, _IMAGE_DEFAULT_EXT))
    if media_type.startswith("video/"):
        subtype = media_type.split("/", 1)[1]
        return ("video", _VIDEO_SUBTYPE_EXT.get(subtype, _VIDEO_DEFAULT_EXT))
    return None


def _url_suffix(url: str) -> str:
    """The lowercased suffix of the URL path (e.g. ".jpg"), or "" if none."""
    return Path(urlsplit(url).path).suffix.lower()


def _from_url_extension(url: str) -> tuple[str, str] | None:
    """Map the URL's own suffix to (type, that same suffix), or None if unmapped."""
    suffix = _url_suffix(url)
    mapped = _EXT_TO_TYPE.get(suffix)
    if mapped is None:
        return None
    return (mapped, suffix)


def _safe_guess(body: bytes | None):
    """``filetype.guess`` guarded so a malformed byte sequence yields None, not a raise.

    The single home for magic-byte sniffing (reused by ``guess_mime`` and by
    ``llm_fallback``), so the try/except lives in exactly one place (DRY).
    """
    if not body:
        return None
    try:
        return filetype.guess(body)
    except Exception:  # pragma: no cover - defensive: sniffing must never raise
        return None


def guess_mime(body: bytes | None) -> str | None:
    """The sniffed MIME string, or None if unknown/unsniffable. Never raises."""
    kind = _safe_guess(body)
    return kind.mime if kind is not None else None


def _from_magic(body: bytes | None) -> tuple[str, str] | None:
    """Sniff magic bytes via ``filetype``; map to (type, ext) or None. Never raises."""
    kind = _safe_guess(body)
    if kind is None:
        return None
    mime = kind.mime
    ext = "." + kind.extension
    if mime == "application/pdf":
        return ("pdf", ext)
    if mime.startswith("image/"):
        return ("image", ext)
    if mime.startswith("video/"):
        return ("video", ext)
    return None


def classify(body: bytes | None, headers: Mapping[str, str], url: str) -> tuple[str, str]:
    """Return ``(type, ext)`` for a fetched response. Pure; never raises.

    Layered in strict priority: header -> URL extension -> magic sniff -> ``other``. The
    ``ext`` follows the deciding layer and is always non-empty (canonical per type, the
    url's own suffix, or ``.bin`` for a truly unknown ``other``).
    """
    try:
        media_type = _header_media_type(headers)
        if media_type is not None:
            decided = _from_header(media_type)
            if decided is not None:
                logger.debug("classify %s -> %s by header (%s)", url, decided[0], media_type)
                return decided

        decided = _from_url_extension(url)
        if decided is not None:
            logger.debug("classify %s -> %s by url extension", url, decided[0])
            return decided

        decided = _from_magic(body)
        if decided is not None:
            logger.debug("classify %s -> %s by magic sniff", url, decided[0])
            return decided

        suffix = _url_suffix(url)
        ext = suffix if suffix else ".bin"
        logger.debug("classify %s -> other (no layer matched)", url)
        return ("other", ext)
    except Exception:  # pragma: no cover - defensive: classify must never raise
        logger.debug("classify %s -> other (defensive fallback after error)", url, exc_info=True)
        return ("other", ".bin")
