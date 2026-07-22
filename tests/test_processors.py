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

from pathlib import Path

from crawler.fetcher import FetchResult
from crawler.state import State
from crawler.urls import normalize
from crawler.processors import process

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
