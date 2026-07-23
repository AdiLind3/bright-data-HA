# -*- coding: utf-8 -*-
"""Client — thin async adapter over the live target host. Transport + envelope decode
only; no retry/classify/persist, so the mock and live paths stay swap-in identical.

httpx transport failures are translated to stdlib exceptions here (timeouts ->
``TimeoutError``, other transport errors -> ``ConnectionError``) since the retry layer
only catches stdlib exceptions.
"""

from __future__ import annotations

import base64
import contextlib
import logging

import httpx

logger = logging.getLogger(__name__)


async def fetch_direct(url, *, session=None) -> dict:
    """Fetch ``url`` directly and return a mock-shaped envelope.

    ``body`` is base64-encoded (even on error responses) since ``fetch_with_retry``
    base64-decodes it unconditionally. Redirects are not followed.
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
    """Return an async context manager: the injected ``session`` (left open, caller owns
    its lifecycle) or a fresh ``AsyncClient`` the caller opens and closes."""
    if session is not None:
        return contextlib.nullcontext(session)
    return httpx.AsyncClient()
