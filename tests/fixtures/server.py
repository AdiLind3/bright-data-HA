# -*- coding: utf-8 -*-
"""Local Test Fixture HTTP Server.

Serves synthetic web pages, binary assets (PNG, MP4, PDF), header lies, alias routes,
and HTTP error status codes (404, 403, 429, 500) over localhost for crawler E2E testing.
"""

from __future__ import annotations

import contextlib
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import urllib.parse

from tests.fixtures.generate_binary_assets import generate_all_assets

SITE_DIR = (Path(__file__).parent / "site").resolve()


def ensure_site_assets() -> None:
    """Ensure binary assets (logo.png, intro.mp4, doc.pdf) exist in site/assets/."""
    generate_all_assets()


class FixtureRequestHandler(BaseHTTPRequestHandler):
    """Custom HTTP request handler for the crawler test fixture site."""

    def log_message(self, format: str, *args: object) -> None:
        """Silence standard HTTP server logging during tests."""
        pass

    def do_GET(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        # 1. HTTP status error routes
        if path == "/error/404":
            self._send_response(404, b"404 Not Found", "text/plain")
            return

        if path == "/error/403":
            self._send_response(403, b"403 Forbidden", "text/plain")
            return

        if path == "/error/429":
            self._send_response(
                429,
                b"429 Too Many Requests",
                "text/plain",
                extra_headers={"Retry-After": "0.1"},
            )
            return

        if path == "/error/500":
            self._send_response(500, b"500 Internal Server Error", "text/plain")
            return

        # 2. Alias route: /dup_alias.html -> duplicate.html (HTTP 200)
        if path == "/dup_alias.html":
            file_path = SITE_DIR / "duplicate.html"
            self._serve_file(file_path, content_type="text/html")
            return

        # 3. Header lie route: /assets/header_lie.jpg -> serves valid HTML with image/jpeg Content-Type
        if path == "/assets/header_lie.jpg":
            file_path = SITE_DIR / "assets" / "header_lie.jpg"
            self._serve_file(file_path, content_type="image/jpeg")
            return

        # 4. Map request path to static file in SITE_DIR
        rel_path = path.lstrip("/")
        if not rel_path or path == "/":
            file_path = SITE_DIR / "index.html"
        else:
            file_path = (SITE_DIR / rel_path).resolve()

        # Path traversal guard
        try:
            file_path.relative_to(SITE_DIR)
        except ValueError:
            self._send_response(403, b"403 Forbidden", "text/plain")
            return

        if not file_path.exists() or not file_path.is_file():
            self._send_response(404, b"404 Not Found", "text/plain")
            return

        # Serve static file with inferred Content-Type
        content_type = self._guess_content_type(file_path)
        self._serve_file(file_path, content_type=content_type)

    def _serve_file(self, file_path: Path, content_type: str) -> None:
        try:
            data = file_path.read_bytes()
            self._send_response(200, data, content_type)
        except Exception:
            self._send_response(500, b"Internal File Reading Error", "text/plain")

    def _send_response(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _guess_content_type(self, file_path: Path) -> str:
        ext = file_path.suffix.lower()
        if ext in (".html", ".htm"):
            return "text/html"
        if ext == ".png":
            return "image/png"
        if ext == ".mp4":
            return "video/mp4"
        if ext == ".pdf":
            return "application/pdf"
        if ext in (".jpg", ".jpeg"):
            return "image/jpeg"
        ct, _ = mimetypes.guess_type(str(file_path))
        return ct or "application/octet-stream"


class LocalFixtureServer:
    """Server runner for hosting the synthetic test site fixture."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.port = port
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.server_port: int | None = None

    def start(self) -> str:
        """Ensure binary assets exist, start server thread, and return base URL."""
        ensure_site_assets()
        self.httpd = ThreadingHTTPServer((self.host, self.port), FixtureRequestHandler)
        self.server_port = self.httpd.server_port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return f"http://{self.host}:{self.server_port}/"

    def stop(self) -> None:
        """Shutdown the HTTP server cleanly."""
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.thread:
            self.thread.join(timeout=2.0)
            self.thread = None

    @property
    def base_url(self) -> str:
        if not self.server_port:
            raise RuntimeError("Server is not running")
        return f"http://{self.host}:{self.server_port}/"


@contextlib.contextmanager
def run_fixture_server(host: str = "127.0.0.1", port: int = 0):
    """Context manager for running the LocalFixtureServer."""
    server = LocalFixtureServer(host=host, port=port)
    url = server.start()
    try:
        yield url
    finally:
        server.stop()
