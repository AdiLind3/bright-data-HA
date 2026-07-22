# -*- coding: utf-8 -*-
"""Client — the thin async adapter over the live black-box endpoint (R2b).

Single responsibility: transport plus envelope decode. It performs one
``GET /fetch?url=<target>`` and returns the decoded envelope
``{"statusCode", "headers", "body"}``; it does not retry, classify, follow links, or
persist. Keeping it thin lets the mock and live endpoints stay swap-in identical.

The resource's real status lives inside the JSON envelope (``statusCode``), so we
never call ``raise_for_status()``. ``body`` is base64 for real content and ``None``
for an error/empty status; we decode it back to bytes, preserving ``None``.

httpx transport failures are translated at this boundary — timeouts to
``TimeoutError``, other transport errors to ``ConnectionError`` — because the retry
layer (``fetcher.fetch_with_retry``) only catches stdlib exceptions. Only the network
call is wrapped, so a JSON/parse bug still surfaces instead of being mislabeled.
"""

from __future__ import annotations

import base64
import contextlib
import logging

import httpx

logger = logging.getLogger(__name__)

_DEFAULT_BASE = "http://mock-api.mock.com/fetch"


def _decode_body(raw: str | None) -> bytes | None:
    """Base64-decode the envelope body, preserving ``None``.

    Uses ``raw is None``, not truthiness: an empty 200 body arrives as ``""`` and must
    decode to ``b""`` rather than collapse to None.
    """
    return None if raw is None else base64.b64decode(raw)


async def fetch_url(url, *, session=None, base: str = _DEFAULT_BASE) -> dict:
    """Fetch ``url`` through the black-box endpoint and return its decoded envelope.

    Passes the target via ``params`` so httpx percent-encodes it exactly once. Reuses an
    injected ``session`` when given, else opens a short-lived ``AsyncClient``. Returns
    ``{"statusCode": int, "headers": dict, "body": bytes | None}``.
    """
    async with _client(session) as client:
        try:
            response = await client.get(base, params={"url": url})
        except httpx.TimeoutException as exc:
            # Subclass of TransportError, so this except MUST come first.
            raise TimeoutError(str(exc)) from exc
        except httpx.TransportError as exc:
            raise ConnectionError(str(exc)) from exc

    envelope = response.json()
    logger.debug("fetched %s -> status %s", url, envelope.get("statusCode"))
    return {
        "statusCode": envelope["statusCode"],
        "headers": dict(envelope["headers"]),
        "body": _decode_body(envelope["body"]),
    }


async def fetch_direct(url, *, session=None) -> dict:
    """Fetch a real URL directly (no gateway) and return a mock-shaped envelope.

    Unlike ``fetch_url`` (which talks to the JSON gateway), this hits the target host
    itself with one ``GET``. It returns ``{"statusCode", "headers", "body"}`` where ``body``
    is **base64-encoded** — the exact shape ``fetch_with_retry`` expects, since that layer
    base64-*decodes* the body itself. Encoding is unconditional (even for error responses);
    the fetcher only reads ``body`` on a 200, so carrying it on an error row is harmless.

    Redirects are not followed (YAGNI: the fixture and PRD have no 3xx). Transport failures
    are translated to stdlib exceptions so the retry layer (which only catches stdlib) sees
    them: timeouts -> ``TimeoutError`` (caught FIRST, as it subclasses ``TransportError``),
    other transport errors -> ``ConnectionError``.
    """
    async with _client(session) as client:
        try:
            response = await client.get(url, follow_redirects=False)
        except httpx.TimeoutException as exc:
            # Subclass of TransportError, so this except MUST come first.
            raise TimeoutError(str(exc)) from exc
        except httpx.TransportError as exc:
            raise ConnectionError(str(exc)) from exc

    body = base64.b64encode(response.content).decode("ascii")
    logger.debug("fetched(direct) %s -> status %s", url, response.status_code)
    return {
        "statusCode": response.status_code,
        "headers": dict(response.headers),
        "body": body,
    }


def _client(session):
    """Return the async context manager the caller should ``async with``.

    An injected ``session`` is wrapped in ``nullcontext`` so the caller's ``async with``
    leaves it open (its lifecycle is the caller's); the fallback ``AsyncClient`` is a
    fresh one the caller opens and closes.
    """
    if session is not None:
        return contextlib.nullcontext(session)
    return httpx.AsyncClient()
