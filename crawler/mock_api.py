"""In-memory mock of the black-box HTTP endpoint (``GET /fetch?url=``).

An injectable stub of the endpoint the crawler fetches through. It mirrors the live
wire shape exactly (see ``client.py``): a call returns ``{"statusCode", "headers",
"body"}`` where ``body`` is base64 bytes on success and ``None`` on error. Mock and
live are swap-in identical, so the crawler cannot tell them apart.

Supports scripted failure sequences so a single URL can return different codes across
attempts (429 then 200, 500 x3 then fail) — the case the retry logic must handle.
Stdlib only.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Returned when a URL has neither registered content nor a scripted status.
_NOT_FOUND = 404


@dataclass
class MockEndpoint:
    """A deterministic, injectable stand-in for the fetch endpoint.

    Given a URL, returns the endpoint envelope. 200 content and scripted failure
    sequences are registered up front by the test/harness; no global state, no real IO.
    """

    # url -> (content_type, raw body bytes) for deterministic 200 responses.
    _content: dict[str, tuple[str, bytes]] = field(default_factory=dict)
    # url -> queued status codes, consumed one per call (front to back).
    _scripted: dict[str, list[int]] = field(default_factory=dict)

    def add(self, url: str, content_type: str, body: bytes) -> None:
        """Register the 200-response content served for ``url``."""
        self._content[url] = (content_type, body)

    def script_failures(self, url: str, statuses: list[int]) -> None:
        """Queue status codes returned for ``url``, one per call (e.g. ``[429, 500, 200]``).

        When the queue drains, :meth:`fetch` falls back to the registered 200 content,
        or 404 if the URL is unknown.
        """
        self._scripted[url] = list(statuses)

    async def fetch(self, url: str) -> dict:
        """Return the endpoint envelope for ``url``.

        The duck-typed callable the fetcher depends on: the crawler is handed
        ``endpoint.fetch`` and cannot tell mock from live. Awaitable but non-blocking.
        """
        await asyncio.sleep(0)  # yield control; keep the coroutine truly async

        status = self._next_status(url)
        if status == 200:
            content_type, body = self._content.get(
                url, ("application/octet-stream", b"")
            )
            envelope = {
                "statusCode": 200,
                "headers": {"Content-Type": content_type},
                "body": base64.b64encode(body).decode("ascii"),
            }
        else:
            envelope = {"statusCode": status, "headers": {}, "body": None}

        logger.debug("mock fetch %s -> %d", url, status)
        return envelope

    def _next_status(self, url: str) -> int:
        """Resolve this call's status: scripted queue first, then content, then 404."""
        queue = self._scripted.get(url)
        if queue:
            return queue.pop(0)
        if url in self._content:
            return 200
        return _NOT_FOUND
