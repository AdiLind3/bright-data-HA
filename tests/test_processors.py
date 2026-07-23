# -*- coding: utf-8 -*-
"""Tests for crawler.processors.process — route -> save -> extract -> ManifestRecord.

Written test-first from PLAN_R3_processors section 4 and PRD section 6. `process` routes a
FetchResult by classified type, writes the bytes under out_dir/<type>/, extracts the one
required metadata field set, and returns a ManifestRecord. Extraction degrades to None on
bad/corrupt bytes and over the size guard, never raising; the file is always saved.

These are async tests (pytest-asyncio asyncio_mode=auto). Filesystem output goes under the
per-test tmp_path so every test is hermetic. Binary bodies come from the committed real
fixtures (1x1 PNG, 1-page PDF).
"""

import logging
from pathlib import Path

from crawler.fetcher import FetchResult
from crawler.state import State
from crawler.urls import normalize
from crawler.processors import _html_meta, _image_meta, _video_meta, process
from tests.fixtures.generate_binary_assets import generate_intro_mp4

FIXTURES = Path(__file__).parent / "fixtures"
PNG_BYTES = (FIXTURES / "pixel.png").read_bytes()
PDF_BYTES = (FIXTURES / "onepage.pdf").read_bytes()

HTML_BODY = (
    b"<!doctype html><html><head><title>Hi</title></head>"
    b'<body><a href="https://example.com/one">1</a>'
    b'<a href="/two">2</a></body></html>'
)


def _result(url: str, content_type: str, body: bytes) -> FetchResult:
    """Build a successful FetchResult with the given Content-Type and body."""
    return FetchResult(
        url=url,
        status=200,
        ok=True,
        headers={"Content-Type": content_type},
        body=body,
        reason="ok",
    )


async def test_real_png_extracts_dimensions_and_saves(tmp_path):
    """A real 1x1 PNG routes to image, records width/height=1, saves to disk, status=saved."""
    result = _result("https://x.com/p.png", "image/png", PNG_BYTES)
    record = await process(result, tmp_path, State())
    assert record.type == "image"
    assert record.metadata["width"] == 1
    assert record.metadata["height"] == 1
    assert record.status == "saved"
    assert Path(record.path).exists()


async def test_pdf_extracts_page_count_and_saves(tmp_path):
    """A real 1-page PDF routes to pdf, records page_count>=1, status=saved."""
    result = _result("https://x.com/doc.pdf", "application/pdf", PDF_BYTES)
    record = await process(result, tmp_path, State())
    assert record.type == "pdf"
    assert record.metadata["page_count"] >= 1
    assert record.status == "saved"


async def test_garbage_routed_as_image_degrades_to_null(tmp_path):
    """Corrupt bytes claiming to be a PNG: dims degrade to None, file still saved, no raise."""
    result = _result("https://x.com/broken.png", "image/png", b"not a real png at all")
    record = await process(result, tmp_path, State())
    assert record.type == "image"
    assert record.metadata["width"] is None
    assert record.metadata["height"] is None
    assert record.status == "saved"
    assert Path(record.path).exists()


async def test_html_extracts_title_and_links(tmp_path):
    """HTML routes to html, records title + link_count, and returns the raw hrefs on the record."""
    result = _result("https://x.com/page.html", "text/html", HTML_BODY)
    record = await process(result, tmp_path, State())
    assert record.type == "html"
    assert record.metadata["title"] == "Hi"
    assert record.metadata["link_count"] == 2
    assert isinstance(record.links, list)
    assert len(record.links) == 2


async def test_size_guard_skips_parsing_but_saves(tmp_path):
    """Over max_content_bytes the parser is skipped: size_bytes recorded, dims None, saved."""
    body = PNG_BYTES  # longer than the 10-byte cap below
    result = _result("https://x.com/big.png", "image/png", body)
    record = await process(result, tmp_path, State(), max_content_bytes=10)
    assert record.size_bytes == len(body)
    assert record.metadata["width"] is None
    assert record.metadata["height"] is None
    assert record.status == "saved"


async def test_other_asset_registers_descriptor(tmp_path):
    """An unclassifiable asset lands in `other/`, saved, and registers a pending descriptor."""
    url = "https://x.com/weird"
    result = _result(url, "application/x-unknown", b"\x00\x01\x02unknownblob")
    state = State()
    record = await process(result, tmp_path, state)
    assert record.type == "other"
    assert "other" in Path(record.path).parts
    assert len(state.pending_other) == 1
    assert state.pending_other[0].url == url


async def test_record_normalized_url_matches_normalize(tmp_path):
    """The record's normalized_url is exactly normalize(url) — one dedup key, no duplication."""
    url = "https://x.com/page.html"
    record = await process(_result(url, "text/html", HTML_BODY), tmp_path, State())
    assert record.normalized_url == normalize(url)


# --- _image_meta: SVG is an image by classification, but Pillow can't decode it -----------
#
# .svg routes to type "image" (it is one), but Pillow only decodes raster formats, so
# Image.open always raises UnidentifiedImageError for SVG bytes. That's not a real failure --
# it's a permanent, expected condition for every SVG the crawler will ever see -- so it must
# not log at WARNING with a traceback each time. dims stay None (SVG has no fixed raster size).


SVG_BYTES = (
    b'<?xml version="1.0"?>'
    b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
)


def test_image_meta_skips_pillow_for_svg_without_warning(caplog):
    """SVG bytes degrade to null width/height without Pillow raising, and without a
    WARNING-level log (unlike a genuinely corrupt/unrecognized image)."""
    with caplog.at_level(logging.DEBUG, logger="crawler.processors"):
        result = _image_meta(SVG_BYTES, ext=".svg")

    assert result["width"] is None
    assert result["height"] is None
    assert result["size_bytes"] == len(SVG_BYTES)
    assert not any(rec.levelno >= logging.WARNING for rec in caplog.records)


async def test_svg_asset_saves_without_warning_log(tmp_path, caplog):
    """End-to-end: an .svg asset processed via `process` saves as type=image, status=saved,
    with no WARNING-level log emitted for the (expected) Pillow-can't-decode-SVG case."""
    result = _result("https://x.com/pic.svg", "image/svg+xml", SVG_BYTES)
    with caplog.at_level(logging.DEBUG, logger="crawler.processors"):
        record = await process(result, tmp_path, State())

    assert record.type == "image"
    assert record.status == "saved"
    assert record.metadata["width"] is None
    assert not any(rec.levelno >= logging.WARNING for rec in caplog.records)


# --- _html_meta: image/video asset discovery ----------------------------------------------
#
# Root-cause bug found during live investigation: _html_meta only ever looked at <a href>
# anchors, so <img src>, <video src>, and <source src> (nested inside <video>/<picture>) were
# never surfaced as links. Real crawl logs against ynet.co.il and telechofesh.co.il confirmed
# zero images/videos were ever fetched despite genuinely existing in the page HTML (e.g.
# <img src="https://telechofesh.co.il/wp-content/uploads/2014/06/foo.jpeg">). These tests
# assert _html_meta also extracts asset src URLs, in addition to the existing anchor hrefs.


ASSET_HTML_BODY = (
    b"<!doctype html><html><head><title>Assets</title></head><body>"
    b'<a href="https://example.com/page">anchor</a>'
    b'<img src="https://example.com/photo.jpg">'
    b'<video src="https://example.com/clip.mp4"></video>'
    b"<video>"
    b'<source src="https://example.com/clip.webm">'
    b"</video>"
    b"<picture>"
    b'<source src="https://example.com/photo.avif">'
    b'<img src="https://example.com/photo-fallback.jpg">'
    b"</picture>"
    b"</body></html>"
)


def test_html_meta_extracts_img_src():
    """<img src="..."> URLs are surfaced as links, not just <a href> anchors."""
    _title, links = _html_meta(ASSET_HTML_BODY)
    assert "https://example.com/photo.jpg" in links


def test_html_meta_extracts_video_tag_own_src():
    """A <video src="..."> attribute on the <video> tag itself is surfaced as a link."""
    _title, links = _html_meta(ASSET_HTML_BODY)
    assert "https://example.com/clip.mp4" in links


def test_html_meta_extracts_nested_source_src_in_video_and_picture():
    """<source src="..."> nested inside <video> or <picture> (the common HTML5 pattern) is
    surfaced as a link, for both the <video><source> and <picture><source> shapes."""
    _title, links = _html_meta(ASSET_HTML_BODY)
    assert "https://example.com/clip.webm" in links
    assert "https://example.com/photo.avif" in links


def test_html_meta_still_extracts_anchor_hrefs():
    """Regression: existing <a href> extraction keeps working alongside the new asset src
    extraction."""
    _title, links = _html_meta(ASSET_HTML_BODY)
    assert "https://example.com/page" in links


def test_html_meta_skips_assets_with_missing_or_empty_src():
    """img/video/source tags with no src attribute, or an empty/whitespace-only src, are
    skipped gracefully -- no crash, no empty-string/None entries in the returned links."""
    body = (
        b"<!doctype html><html><head><title>Broken</title></head><body>"
        b"<img>"
        b'<img src="">'
        b'<img src="   ">'
        b"<video></video>"
        b'<video src=""></video>'
        b"<source>"
        b'<a href="https://example.com/ok">ok</a>'
        b"</body></html>"
    )
    _title, links = _html_meta(body)
    assert links == ["https://example.com/ok"]


def test_html_meta_dedups_url_shared_across_anchor_and_asset_tags():
    """A URL that appears both as an <a href> and as e.g. an <img src> is only reported once.

    Judgment call: link_count feeds directly into the manifest's metadata["link_count"], and
    the crawler's _enqueue_links dedups by normalized URL anyway before enqueuing -- so a
    duplicate raw href here would only inflate the reported count without changing crawl
    behavior. _html_meta dedups (preserving first-seen order) so link_count reflects the
    number of distinct resources discovered on the page.
    """
    body = (
        b"<!doctype html><html><head><title>Dup</title></head><body>"
        b'<a href="https://example.com/shared.jpg">link</a>'
        b'<img src="https://example.com/shared.jpg">'
        b"</body></html>"
    )
    _title, links = _html_meta(body)
    assert links.count("https://example.com/shared.jpg") == 1
    assert len(links) == 1


# --- _video_meta: degrades to duration=None when pymediainfo can't read the file ----------
#
# The synthetic intro.mp4 fixture (tests/fixtures/generate_binary_assets.py) has only an
# ftyp box and an mvhd box -- no real track/sample data -- so pymediainfo.MediaInfo.parse
# reads no track duration for it. `_video_meta` relies on pymediainfo alone (no hand-rolled
# MP4 box parsing), so it honestly reports duration=None for such stubs; tests/test_eval.py
# Axis 4 only checks duration accuracy when the crawler DID recover one.


def test_video_meta_degrades_to_null_duration_when_pymediainfo_finds_no_track(tmp_path):
    """intro.mp4-shaped stub (ftyp + mvhd, no track data): pymediainfo alone yields no
    duration, and _video_meta does not hand-parse the mvhd box, so duration is None."""
    mp4_path = generate_intro_mp4(tmp_path / "intro.mp4")
    size_bytes = mp4_path.stat().st_size

    result = _video_meta(str(mp4_path), size_bytes)

    assert result["duration"] is None
    assert result["size_bytes"] == size_bytes


def test_video_meta_degrades_to_null_duration_on_unparseable_file(tmp_path):
    """A file pymediainfo can't parse at all still degrades to duration=None gracefully --
    never raises."""
    garbage_path = tmp_path / "not_a_video.mp4"
    garbage_path.write_bytes(b"this is not an mp4 file at all")
    size_bytes = garbage_path.stat().st_size

    result = _video_meta(str(garbage_path), size_bytes)

    assert result["duration"] is None
    assert result["size_bytes"] == size_bytes
