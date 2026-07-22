# -*- coding: utf-8 -*-
"""Client — the thin async adapter over the live black-box endpoint (R2b).

Single responsibility: transport plus envelope decode, nothing more. It performs
one ``GET /fetch?url=<target>`` and hands back the decoded envelope
``{"statusCode", "headers", "body"}``. It deliberately does NOT retry, classify a
status, follow links, or persist anything — those concerns live in ``fetcher.py``,
``processors.py`` and elsewhere. Keeping this layer thin lets the mock endpoint and
the real one stay swap-in identical (Dependency Inversion).

Wire-format assumption: the endpoint answers every call with a JSON envelope. The
resource's real status lives INSIDE that JSON (``statusCode``), so we never call
``raise_for_status()`` on the HTTP wrapper. ``body`` is base64-ASCII for real
content and ``None`` for an error/empty status; we base64-decode it back to the
original bytes, preserving ``None``.

Error-translation rationale: the retry layer that wraps this adapter
(``fetcher.fetch_with_retry``) catches only stdlib ``(ConnectionError,
TimeoutError, OSError)``. So we translate httpx transport failures at this boundary
-- a timeout to ``TimeoutError`` and any other transport error to ``ConnectionError``
-- so the raw httpx exception never escapes and every transient network failure is
seen by the retry policy. Only the network call is wrapped; a JSON/parse bug must
surface normally rather than be mislabeled as a transport error.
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

    Uses ``raw is None`` (not truthiness): an empty 200 body arrives as ``""``,
    which is real content and must decode to ``b""`` rather than collapse to None.
    """
    return None if raw is None else base64.b64decode(raw)


async def fetch_url(url, *, session=None, base: str = _DEFAULT_BASE) -> dict:
    """Fetch ``url`` through the black-box endpoint and return its decoded envelope.

    Passes the target via ``params={"url": url}`` so httpx percent-encodes it exactly
    once. Uses the injected ``session`` when given (a shared client in real runs);
    otherwise opens a short-lived ``AsyncClient`` for this one call. Returns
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


def _client(session):
    """Return the async context manager the caller should ``async with``.

    Keeps the request/parse logic single-sourced (DRY): an injected ``session`` is
    wrapped in ``nullcontext`` so the caller's ``async with`` leaves it open (its
    lifecycle is the caller's), while the fallback ``AsyncClient`` is a fresh one the
    caller's ``async with`` opens and closes.
    """
    if session is not None:
        return contextlib.nullcontext(session)
    return httpx.AsyncClient()
