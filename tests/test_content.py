# -*- coding: utf-8 -*-
"""Tests for crawler.content.classify — the layered classification chain (PRD section 6).

Written test-first from PLAN_R3_processors section 4. `classify` is pure and must never
raise: it maps a fetched response to (type, ext) through header -> URL extension ->
magic-byte sniff -> `other`. Each test states the intent, the inputs (body/headers/url),
and the expected (type, ext).

The magic-sniff case uses the committed real 1x1 PNG fixture so the sniff layer is
exercised against genuine PNG signature bytes, not a hand-forged header.
"""

from pathlib import Path

from crawler.content import classify

FIXTURES = Path(__file__).parent / "fixtures"
PNG_BYTES = (FIXTURES / "pixel.png").read_bytes()

# A tiny well-formed HTML body; small enough to inline everywhere it is needed.
HTML_BYTES = b"<!doctype html><html><head><title>Hi</title></head><body>x</body></html>"


def test_header_html_beats_lying_png_extension():
    """Content-Type header is primary: text/html on a .png URL routes to HTML."""
    assert classify(HTML_BYTES, {"Content-Type": "text/html"}, "https://x.com/x.png") == ("html", ".html")


def test_header_image_beats_html_extension():
    """image/png header on a .html URL routes to image (header wins over extension)."""
    assert classify(PNG_BYTES, {"Content-Type": "image/png"}, "https://x.com/x.html") == ("image", ".png")


def test_html_body_overrides_lying_image_header():
    """Header lie (A11): an HTML body served as image/jpeg on a .jpg URL sniffs to HTML.

    This is the exact header_lie.jpg harness fixture: a real HTML page fronted by a binary
    Content-Type. An unmistakable HTML body must win over the lying header, not become image.
    """
    assert classify(HTML_BYTES, {"Content-Type": "image/jpeg"}, "https://x.com/header_lie.jpg") == ("html", ".html")


def test_html_body_override_does_not_over_fire_on_real_image():
    """Guard: a genuine PNG body under a (wrong) image/jpeg header stays image, not html.

    Only bodies that genuinely start with HTML may override the header; real binary bytes
    must not be dragged to ("html", ".html") by the new sniff.
    """
    result_type, _ext = classify(PNG_BYTES, {"Content-Type": "image/jpeg"}, "https://x.com/photo.jpg")
    assert result_type == "image"


def test_html_body_without_doctype_and_leading_space_overrides_header():
    """A `<html>`-lead body (no doctype, leading whitespace/BOM) still sniffs as HTML over a video header."""
    body = b"\xef\xbb\xbf   \n<html><head></head><body>hi</body></html>"
    assert classify(body, {"Content-Type": "video/mp4"}, "https://x.com/clip.mp4") == ("html", ".html")


def test_header_pdf_and_video():
    """application/pdf -> pdf; video/mp4 -> video, both decided purely by header."""
    assert classify(b"%PDF-1.4", {"Content-Type": "application/pdf"}, "https://x.com/a") == ("pdf", ".pdf")
    assert classify(b"\x00\x00\x00\x20ftyp", {"Content-Type": "video/mp4"}, "https://x.com/b") == ("video", ".mp4")


def test_missing_header_falls_back_to_url_extension():
    """With no Content-Type, the URL extension decides: .jpg -> image."""
    assert classify(b"\xff\xd8\xff", {}, "https://x.com/photo.jpg") == ("image", ".jpg")


def test_generic_header_useless_ext_magic_sniff_wins():
    """Generic octet-stream header + no extension: the magic-byte sniff rescues real PNG bytes."""
    assert classify(PNG_BYTES, {"Content-Type": "application/octet-stream"}, "https://x.com/blob") == ("image", ".png")


def test_content_type_params_stripped():
    """A `; charset=utf-8` parameter is stripped before mapping the media type."""
    assert classify(HTML_BYTES, {"Content-Type": "text/html; charset=utf-8"}, "https://x.com/p") == ("html", ".html")


def test_all_layers_fail_yields_other():
    """Unknown header, no extension, and unrecognized bytes fall through to `other`."""
    result_type, _ext = classify(
        b"\x00\x01\x02not-a-known-format",
        {"Content-Type": "application/x-unknown"},
        "https://x.com/weird",
    )
    assert result_type == "other"


def test_body_none_does_not_raise():
    """A null body must not crash: classify falls back to header/extension and still returns."""
    assert classify(None, {"Content-Type": "text/html"}, "https://x.com/x") == ("html", ".html")


def test_classify_never_raises_across_all_shapes():
    """Defensive sweep: none of the representative input shapes may raise."""
    cases = [
        (HTML_BYTES, {"Content-Type": "text/html"}, "https://x.com/x.png"),
        (PNG_BYTES, {"Content-Type": "image/png"}, "https://x.com/x.html"),
        (b"", {}, "https://x.com/photo.jpg"),
        (PNG_BYTES, {"Content-Type": "application/octet-stream"}, "https://x.com/blob"),
        (b"\x00\x01\x02", {"Content-Type": "application/x-unknown"}, "https://x.com/weird"),
        (None, {"Content-Type": "text/html"}, "https://x.com/x"),
        (None, {}, "https://x.com/"),
    ]
    for body, headers, url in cases:
        result = classify(body, headers, url)
        assert isinstance(result, tuple) and len(result) == 2
