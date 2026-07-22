# -*- coding: utf-8 -*-
"""Tests for crawler.client — the thin async live-endpoint adapter (R2b).

Written test-first from the R2b spec before any implementation exists. These are
self-contained UNIT tests: they do NOT touch the network. We inject an
``httpx.MockTransport(handler)`` into an ``httpx.AsyncClient`` and pass that client
in as the ``session=`` seam, so every branch of ``fetch_url`` is pinned offline.

What ``fetch_url`` must do (pinned below):
  * GET ``base?url=<target>`` with the target passed via httpx ``params={"url": url}``
    so it is percent-encoded EXACTLY ONCE.
  * Parse ``response.json()`` as the envelope ``{"statusCode", "headers", "body"}`` and
    return it, with ``body`` base64-DECODED to ``bytes`` (``None`` preserved), and
    ``headers`` as a plain ``dict``. It does NOT act on ``statusCode``.
  * TRANSLATE transport errors to stdlib types: an httpx timeout -> ``TimeoutError``;
    any other httpx transport error -> ``ConnectionError``. The raw httpx exception
    must never escape.
"""

import base64

import httpx
import pytest

from crawler.client import fetch_url
from crawler.mock_api import MockEndpoint


# ---------------------------------------------------------------------------
# Test doubles — small readable helpers so every case stays DRY and offline.
# ---------------------------------------------------------------------------


def make_envelope(status: int, headers: dict | None = None, body: bytes | None = None) -> dict:
    """Build the endpoint envelope exactly as the wire delivers it.

    Why: ``body`` on the wire is base64-ASCII for real content and ``None`` for an
    error/empty status. Mirroring that here means the test feeds ``fetch_url`` the
    same shape the live ``/fetch`` returns, so the decode path is exercised faithfully.
    """
    encoded = None if body is None else base64.b64encode(body).decode("ascii")
    return {"statusCode": status, "headers": headers or {}, "body": encoded}


def client_for(handler) -> httpx.AsyncClient:
    """An AsyncClient wired to a MockTransport running ``handler`` — no sockets.

    Why: ``fetch_url`` depends on a duck-typed httpx client (Dependency Inversion).
    Injecting a MockTransport lets the handler inspect the outgoing request and return
    a canned ``/fetch`` response (or raise a transport error) with zero network.
    """
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def respond_with(envelope: dict):
    """A handler that answers every /fetch call with ``envelope`` as the JSON body."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=envelope)

    return handler


# ---------------------------------------------------------------------------
# Case 1 — happy path: 200 envelope decodes to raw bytes, headers preserved
# ---------------------------------------------------------------------------


async def test_happy_path_decodes_body_and_preserves_headers():
    payload = b"<html>hello</html>"
    envelope = make_envelope(200, {"Content-Type": "text/html"}, payload)

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/page", session=session)

    assert result["statusCode"] == 200
    assert result["headers"]["Content-Type"] == "text/html"
    assert result["body"] == payload  # base64-decoded back to the original bytes


# ---------------------------------------------------------------------------
# Case 2 — null body: an error envelope keeps body as None (no decode attempted)
# ---------------------------------------------------------------------------


async def test_null_body_stays_none():
    envelope = make_envelope(404, {}, None)

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/missing", session=session)

    assert result["statusCode"] == 404
    assert result["body"] is None


# ---------------------------------------------------------------------------
# Case 3 — empty body: an empty 200 decodes to b"" (NOT None)
# ---------------------------------------------------------------------------


async def test_empty_body_decodes_to_empty_bytes_not_none():
    # Pins an `is None` guard vs a truthiness check: "" is falsy but is real content,
    # so it must decode to b"" and never collapse to None.
    envelope = make_envelope(200, {"Content-Type": "text/plain"}, b"")

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/empty", session=session)

    assert result["statusCode"] == 200
    assert result["body"] == b""
    assert result["body"] is not None


# ---------------------------------------------------------------------------
# Case 4 — URL encoding: the target is percent-encoded exactly once
# ---------------------------------------------------------------------------


async def test_target_url_is_percent_encoded_exactly_once():
    # A hostile target with query delimiters, a space, and a non-ASCII char. httpx's
    # params={"url": url} must encode it once; the handler recovers it by decoding the
    # `url` query param, which must round-trip back to the ORIGINAL (proving one, not
    # two, layers of encoding).
    target = "http://site.com/a?b=1&c=2 déf"
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return httpx.Response(200, json=make_envelope(200, {}, b"ok"))

    async with client_for(handler) as session:
        await fetch_url(target, session=session)

    request_url = seen[0]
    # Decoded exactly once -> back to the original target.
    assert request_url.params["url"] == target
    # Double-encoding would turn a '%20' into '%2520'; assert that never happened.
    assert "%2520" not in str(request_url)


# ---------------------------------------------------------------------------
# Case 5 — multiple headers reach the caller unchanged, as a plain dict
# ---------------------------------------------------------------------------


async def test_multiple_headers_preserved_as_plain_dict():
    envelope = make_envelope(
        200, {"Content-Type": "application/pdf", "Retry-After": "5"}, b"%PDF-1.4"
    )

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/doc.pdf", session=session)

    assert isinstance(result["headers"], dict)
    assert result["headers"]["Content-Type"] == "application/pdf"
    assert result["headers"]["Retry-After"] == "5"


# ---------------------------------------------------------------------------
# Case 6 — non-200 envelope returned verbatim; adapter does not act on status
# ---------------------------------------------------------------------------


async def test_non_200_envelope_returned_verbatim():
    envelope = make_envelope(429, {"Retry-After": "5"}, None)

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/throttled", session=session)

    assert result["statusCode"] == 429
    assert result["headers"]["Retry-After"] == "5"
    assert result["body"] is None


# ---------------------------------------------------------------------------
# Case 7 — base64 round-trip of non-UTF8 bytes is exact
# ---------------------------------------------------------------------------


async def test_base64_roundtrip_of_binary_bytes_is_exact():
    fixture = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\xfd"
    envelope = make_envelope(200, {"Content-Type": "image/png"}, fixture)

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/logo.png", session=session)

    assert result["body"] == fixture


# ---------------------------------------------------------------------------
# Case 8 — transport-error translation to stdlib exception types
# ---------------------------------------------------------------------------


async def test_connect_error_is_translated_to_connection_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with client_for(handler) as session:
        with pytest.raises(ConnectionError):
            await fetch_url("http://x.com/down", session=session)


async def test_read_timeout_is_translated_to_timeout_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async with client_for(handler) as session:
        with pytest.raises(TimeoutError):
            await fetch_url("http://x.com/slow", session=session)


async def test_raw_httpx_error_does_not_escape():
    # Belt-and-braces: the raised type must be the stdlib one, never the httpx original.
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with client_for(handler) as session:
        try:
            await fetch_url("http://x.com/down", session=session)
        except ConnectionError:
            pass  # expected stdlib type
        except httpx.HTTPError:  # pragma: no cover - would mean no translation happened
            pytest.fail("raw httpx error escaped instead of being translated")


# ---------------------------------------------------------------------------
# Case 9 — anti-drift: live adapter agrees with the mock on the base64 convention
# ---------------------------------------------------------------------------


async def test_agrees_with_mock_endpoint_base64_convention():
    # Register bytes on the mock, get ITS envelope, feed that as the /fetch JSON body,
    # and confirm fetch_url recovers the exact bytes. Proves live client and mock share
    # one base64 convention, so swapping them stays transparent to the crawler.
    original = b"body via mock \xe2\x9c\x94 bytes"
    endpoint = MockEndpoint()
    endpoint.add("http://x.com/shared", "text/plain", original)
    envelope = await endpoint.fetch("http://x.com/shared")

    async with client_for(respond_with(envelope)) as session:
        result = await fetch_url("http://x.com/shared", session=session)

    assert result["body"] == original
