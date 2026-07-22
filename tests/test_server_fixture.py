# -*- coding: utf-8 -*-
"""Unit test suite for LocalFixtureServer and synthetic fixture site files."""

import urllib.request
import urllib.error
import pypdf
import io
from PIL import Image
import filetype

from tests.fixtures.server import LocalFixtureServer, run_fixture_server


def test_server_dynamic_port_and_lifecycle():
    """Verify server starts dynamically on port 0 and shuts down cleanly."""
    server = LocalFixtureServer()
    base_url = server.start()
    try:
        assert base_url.startswith("http://127.0.0.1:")
        assert server.server_port is not None
        assert server.server_port > 0

        # Verify endpoint responds
        req = urllib.request.Request(base_url)
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            content = resp.read()
            assert b"Synthetic Test Site" in content
    finally:
        server.stop()

    assert server.httpd is None
    assert server.thread is None


def test_server_context_manager():
    """Verify run_fixture_server context manager lifecycle."""
    with run_fixture_server() as base_url:
        assert base_url.startswith("http://127.0.0.1:")
        with urllib.request.urlopen(base_url) as resp:
            assert resp.status == 200


def test_server_serves_html_and_links():
    """Verify HTML pages are served with text/html and contain expected interlinks."""
    with run_fixture_server() as base_url:
        # Index page
        with urllib.request.urlopen(base_url + "index.html") as resp:
            assert resp.status == 200
            assert "text/html" in resp.headers.get("Content-Type")
            body = resp.read().decode("utf-8")
            assert 'href="page1.html"' in body
            assert 'href="/page2.html"' in body
            assert 'href="/assets/logo.png"' in body
            assert 'href="/assets/header_lie.jpg"' in body
            assert 'href="/error/404"' in body

        # Page 1
        with urllib.request.urlopen(base_url + "page1.html") as resp:
            assert resp.status == 200
            assert "text/html" in resp.headers.get("Content-Type")
            body = resp.read().decode("utf-8")
            assert "Page 1 - First Subpage" in body

        # Page 2
        with urllib.request.urlopen(base_url + "page2.html") as resp:
            assert resp.status == 200
            assert "text/html" in resp.headers.get("Content-Type")
            body = resp.read().decode("utf-8")
            assert "Page 2 - Second Subpage" in body


def test_server_serves_binary_assets():
    """Verify real PNG, MP4, and PDF binary assets are served with correct Content-Type and data."""
    with run_fixture_server() as base_url:
        # 1. PNG logo
        with urllib.request.urlopen(base_url + "assets/logo.png") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/png"
            png_bytes = resp.read()
            img = Image.open(io.BytesIO(png_bytes))
            assert img.size == (10, 10)
            assert img.format == "PNG"

        # 2. MP4 video
        with urllib.request.urlopen(base_url + "assets/intro.mp4") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "video/mp4"
            mp4_bytes = resp.read()
            assert mp4_bytes[4:8] == b"ftyp"
            kind = filetype.guess(mp4_bytes)
            assert kind is not None and kind.mime == "video/mp4"

        # 3. PDF document
        with urllib.request.urlopen(base_url + "assets/doc.pdf") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "application/pdf"
            pdf_bytes = resp.read()
            reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
            assert len(reader.pages) == 1
            assert reader.metadata.title == "Synthetic Test Document"


def test_server_header_lie_asset():
    """Verify /assets/header_lie.jpg serves HTML content with Content-Type image/jpeg."""
    with run_fixture_server() as base_url:
        with urllib.request.urlopen(base_url + "assets/header_lie.jpg") as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/jpeg"
            body = resp.read().decode("utf-8")
            assert "<!DOCTYPE html>" in body
            assert "Header Lie Page" in body


def test_server_dup_alias_route():
    """Verify /dup_alias.html serves duplicate.html content with HTTP 200 OK."""
    with run_fixture_server() as base_url:
        with urllib.request.urlopen(base_url + "dup_alias.html") as resp_alias:
            assert resp_alias.status == 200
            alias_body = resp_alias.read().decode("utf-8")

        with urllib.request.urlopen(base_url + "duplicate.html") as resp_direct:
            assert resp_direct.status == 200
            direct_body = resp_direct.read().decode("utf-8")

        assert alias_body == direct_body
        assert "Duplicate Content Page" in alias_body


def test_server_error_routes():
    """Verify /error/404, 403, 429, 500 status codes and headers."""
    with run_fixture_server() as base_url:
        # 404
        try:
            urllib.request.urlopen(base_url + "error/404")
            assert False, "Expected 404 HTTPError"
        except urllib.error.HTTPError as exc:
            assert exc.code == 404

        # 403
        try:
            urllib.request.urlopen(base_url + "error/403")
            assert False, "Expected 403 HTTPError"
        except urllib.error.HTTPError as exc:
            assert exc.code == 403

        # 429
        try:
            urllib.request.urlopen(base_url + "error/429")
            assert False, "Expected 429 HTTPError"
        except urllib.error.HTTPError as exc:
            assert exc.code == 429
            assert exc.headers.get("Retry-After") == "0.1"

        # 500
        try:
            urllib.request.urlopen(base_url + "error/500")
            assert False, "Expected 500 HTTPError"
        except urllib.error.HTTPError as exc:
            assert exc.code == 500
