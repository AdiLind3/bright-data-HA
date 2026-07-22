# -*- coding: utf-8 -*-
"""Shared crawl state. Extended in R4 with the visited set, slug registry, etc.

``pause_until`` is the global 429 back-pressure deadline: the fetcher advances it and
the worker loop throttles until then.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class State:
    """Mutable state shared across all workers of a single crawl."""

    # Monotonic-clock deadline (seconds) to throttle until after a 429; 0.0 means none.
    pause_until: float = 0.0

    def advance_pause(self, until: float) -> None:
        """Advance the pause deadline to ``until`` if later; never stack.

        ``max`` (not addition) keeps near-simultaneous 429s on one deadline instead of
        compounding into the far future and stalling the crawl.
        """
        self.pause_until = max(self.pause_until, until)
