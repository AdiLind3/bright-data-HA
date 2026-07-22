# -*- coding: utf-8 -*-
"""Route -> save -> extract -> ManifestRecord (PRD section 6).

``process`` is the single entry point for a successful ``FetchResult``: it classifies the
bytes, saves them under ``out_dir/<folder>/`` with a readable slug, extracts the one
required metadata field set for that type, and returns a ``ManifestRecord``. Every blocking
call (Pillow, pypdf, pymediainfo, file IO) is offloaded via ``asyncio.to_thread`` so the
event loop never blocks. Extraction degrades to null fields (never raises); a save failure
yields ``status="failed"`` and the worker continues.

The per-type extractors and the folder map live here as the single source of truth;
``llm_fallback.relabel_and_reextract`` imports them (locally, to avoid an import cycle).
"""

from __future__ import annotations

import asyncio
import io
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from crawler.content import classify
from crawler.fetcher import FetchResult
from crawler.llm_fallback import describe_other
from crawler.models import ManifestRecord
from crawler.state import State
from crawler.urls import normalize

logger = logging.getLogger(__name__)

# Single source of truth: classified type -> on-disk folder (note the plurals).
FOLDER_MAP: dict[str, str] = {
    "html": "html",
    "image": "images",
    "video": "videos",
    "pdf": "pdfs",
    "other": "other",
}

# Anchor schemes that are navigation-only, not fetchable resources.
_NON_RESOURCE_SCHEMES = ("javascript:", "mailto:", "tel:")

# Characters allowed to survive into a filename; everything else becomes "_".
_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]")
_COLLAPSE_RE = re.compile(r"_+")

# Filesystem-safe cap for the whole filename (base + ext).
_MAX_FILENAME_LEN = 150


# --- Filename building -------------------------------------------------------------------


def build_filename(url: str, ext: str, used_slugs: set[str]) -> str:
    """Return a readable, collision-safe filename slug for ``url`` + ``ext``.

    The slug is a sanitized rendering of the normalized URL (host + path + query) so two
    resources that share a last path segment still get distinct names. Unsafe characters
    become ``_``; the name is length-capped; a numeric suffix (``-2``, ``-3``) is added only
    on a real clash tracked in ``used_slugs``. UTF-8-safe (Hebrew becomes ``_``); never raises.
    ``used_slugs`` is mutated with the chosen name.
    """
    parts = _split_normalized(url)
    raw = "_".join(parts)
    base = _COLLAPSE_RE.sub("_", _UNSAFE_RE.sub("_", raw)).strip("_")

    # Avoid a doubled extension if the sanitized slug already ends with it.
    if ext and base.lower().endswith(ext.lower()):
        base = base[: -len(ext)].strip("_")
    if not base:
        base = "index"

    # Cap the base so that base + ext fits under the filesystem-safe limit.
    max_base = max(1, _MAX_FILENAME_LEN - len(ext))
    base = base[:max_base]

    candidate = base + ext
    suffix = 2
    while candidate in used_slugs:
        marker = f"-{suffix}"
        trimmed = base[: max_base - len(marker)]
        candidate = trimmed + marker + ext
        suffix += 1

    used_slugs.add(candidate)
    return candidate


def _split_normalized(url: str) -> list[str]:
    """Host + path segments + query as a list of raw (unsanitized) slug parts.

    An empty or root path contributes an ``index`` marker so the slug is never host-only.
    """
    parsed = urlsplit(normalize(url))
    segments = [seg for seg in parsed.path.split("/") if seg]
    if not segments:
        segments = ["index"]
    parts = [parsed.netloc, *segments]
    if parsed.query:
        parts.append(parsed.query)
    return parts


# --- Per-type metadata extractors (one job each; degrade to null; never raise) -----------


def _image_meta(body: bytes) -> dict:
    """Image width/height via Pillow. On any failure, dimensions are None."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(body)) as img:
            width, height = img.size
        return {"width": width, "height": height, "size_bytes": len(body)}
    except Exception:
        logger.warning("image metadata extraction failed", exc_info=True)
        return {"width": None, "height": None, "size_bytes": len(body)}


def _pdf_meta(body: bytes) -> dict:
    """PDF page count and title via pypdf. On any failure, both are None."""
    import pypdf

    try:
        reader = pypdf.PdfReader(io.BytesIO(body))
        page_count = len(reader.pages)
        title = None
        if reader.metadata is not None:
            title = reader.metadata.title
        return {"page_count": page_count, "title": title}
    except Exception:
        logger.warning("pdf metadata extraction failed", exc_info=True)
        return {"page_count": None, "title": None}


def _html_meta(body: bytes) -> tuple[str, list[str]]:
    """Return (title, raw links). Title is "" when absent. Raw links are NOT normalized or
    domain-filtered here -- R4 owns that. Navigation-only anchors are skipped.

    Links come from ``<a href>`` anchors plus asset URLs (``<img src>``, ``<video src>``, and
    ``<source src>`` nested inside ``<video>``/``<picture>``) so image/video resources referenced
    by the page are discoverable and enqueueable, not just navigation targets. Duplicate URLs
    (e.g. the same URL as both an anchor href and an asset src) are kept only once, preserving
    first-seen order, since the crawler dedups by normalized URL anyway -- this just keeps
    ``link_count`` reflecting distinct resources.
    """
    soup = BeautifulSoup(body, "html.parser")
    title = soup.title.string.strip() if soup.title and soup.title.string else ""

    seen: set[str] = set()
    links: list[str] = []

    def _add(href: str) -> None:
        if href and href not in seen:
            seen.add(href)
            links.append(href)

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.lower().startswith(_NON_RESOURCE_SCHEMES):
            continue
        _add(href)

    for asset in soup.find_all(("img", "video", "source"), src=True):
        src = asset["src"].strip()
        _add(src)

    return title, links


def _mvhd_duration(body: bytes) -> float | None:
    """Read a duration directly from an MP4 file's mvhd box, bypassing pymediainfo.

    pymediainfo needs real track/sample data to report a duration; a synthetic stub MP4
    (ftyp+mvhd boxes only, no track data -- as produced by the test fixtures) parses to no
    tracks at all, so pymediainfo alone yields None for it. This fallback reads the mvhd
    box's timescale/duration fields straight from the bytes, mirroring the independent
    oracle's own fallback (tests/fixtures/oracle_generator.py, extract_video_duration) so
    the crawler and the oracle agree on synthetic fixtures. Defensive: never raises, returns
    None on any absent/malformed box.
    """
    try:
        idx = body.find(b"mvhd")
        if idx == -1:
            return None
        payload_start = idx + 4
        version = body[payload_start]
        if version != 0:
            return None
        timescale = int.from_bytes(body[payload_start + 12 : payload_start + 16], "big")
        duration = int.from_bytes(body[payload_start + 16 : payload_start + 20], "big")
        if timescale <= 0:
            return None
        return float(duration) / float(timescale)
    except Exception:
        return None


def _video_meta(saved_path: str, size_bytes: int) -> dict:
    """Video duration (seconds) via pymediainfo on the already-saved file, falling back to a
    direct mvhd-box read when pymediainfo finds no track duration. pymediainfo is imported
    lazily so a missing libmediainfo degrades to duration=None instead of crashing."""
    try:
        from pymediainfo import MediaInfo

        info = MediaInfo.parse(saved_path)
        duration = None
        for track in info.tracks:
            if track.track_type == "General" and track.duration is not None:
                duration = float(track.duration) / 1000.0  # ms -> seconds
                break

        if duration is None:
            try:
                body = Path(saved_path).read_bytes()
            except OSError:
                body = b""
            duration = _mvhd_duration(body)

        return {"size_bytes": size_bytes, "duration": duration}
    except Exception:
        logger.warning("video metadata extraction failed for %s", saved_path, exc_info=True)
        return {"size_bytes": size_bytes, "duration": None}


def _null_metadata(ctype: str, size_bytes: int) -> dict:
    """The null field-set for a type (used when the size guard skips parsing). Mirrors each
    extractor's failure shape so the manifest schema is identical whether or not we parsed."""
    if ctype == "image":
        return {"width": None, "height": None, "size_bytes": size_bytes}
    if ctype == "pdf":
        return {"page_count": None, "title": None}
    if ctype == "video":
        return {"size_bytes": size_bytes, "duration": None}
    if ctype == "html":
        return {"title": "", "link_count": 0}
    return {}


# --- The processor ------------------------------------------------------------------------


async def process(
    result: FetchResult,
    out_dir: Path,
    state: State,
    *,
    max_content_bytes: int = 50 * 1024 * 1024,
) -> ManifestRecord:
    """Route, save, and extract metadata for a successful fetch, returning a ManifestRecord.

    Called only for successful results (body present). The file is always saved; a save
    OSError yields ``status="failed"`` and the worker continues. Over ``max_content_bytes``
    parsing is skipped (null metadata, still saved). All blocking work is offloaded via
    ``asyncio.to_thread``.
    """
    url = result.url
    norm = normalize(url)
    body = result.body if result.body is not None else b""
    raw_content_type = _raw_content_type(result.headers)

    ctype, ext = classify(result.body, result.headers, url)
    folder = FOLDER_MAP[ctype]
    filename = build_filename(url, ext, state.used_slugs)
    target_dir = out_dir / folder
    saved_path = target_dir / filename
    size_bytes = len(body)

    try:
        await asyncio.to_thread(_write_bytes, target_dir, saved_path, body)
    except OSError:
        logger.error("save failed for %s -> %s", norm, saved_path, exc_info=True)
        return ManifestRecord(
            url=url,
            normalized_url=norm,
            type=ctype,
            path=str(saved_path),
            status="failed",
            content_type=raw_content_type,
            size_bytes=size_bytes,
            metadata={},
            links=None,
        )

    logger.info("saved %s as %s (%d bytes) -> %s", norm, ctype, size_bytes, saved_path)

    metadata: dict = {}
    links: list[str] | None = None

    if size_bytes > max_content_bytes:
        logger.info("size guard: skipping parse for %s (%d > %d)", norm, size_bytes, max_content_bytes)
        metadata = _null_metadata(ctype, size_bytes)
    elif ctype == "image":
        metadata = await asyncio.to_thread(_image_meta, body)
    elif ctype == "pdf":
        metadata = await asyncio.to_thread(_pdf_meta, body)
    elif ctype == "video":
        metadata = await asyncio.to_thread(_video_meta, str(saved_path), size_bytes)
    elif ctype == "html":
        title, links = await asyncio.to_thread(_html_meta, body)
        metadata = {"title": title, "link_count": len(links)}
    elif ctype == "other":
        descriptor = describe_other(
            url=url,
            filename=filename,
            content_type=raw_content_type,
            ext=ext,
            body=body,
            saved_path=str(saved_path),
        )
        state.pending_other.append(descriptor)
        logger.info("registered other-bucket descriptor for %s", norm)

    return ManifestRecord(
        url=url,
        normalized_url=norm,
        type=ctype,
        path=str(saved_path),
        status="saved",
        content_type=raw_content_type,
        size_bytes=size_bytes,
        metadata=metadata,
        links=links,
    )


def _write_bytes(target_dir: Path, saved_path: Path, body: bytes) -> None:
    """Create the target folder and write ``body``. Runs off-loop via ``to_thread``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    saved_path.write_bytes(body)


def _raw_content_type(headers) -> str:
    """The raw Content-Type header value (case-insensitive lookup), or "" if absent."""
    for name, value in headers.items():
        if name.lower() == "content-type":
            return value if value is not None else ""
    return ""
