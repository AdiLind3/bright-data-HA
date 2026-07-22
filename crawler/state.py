# -*- coding: utf-8 -*-
"""Shared crawl state — minimal for R2, extended in R4.

``pause_until`` is the global 429 back-pressure deadline: the fetcher advances it and
the worker loop (R4) throttles until then. R4 adds the visited set, slug registry, etc.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class State:
    """Mutable state shared across all workers of a single crawl."""

    # Monotonic-clock deadline (seconds) to throttle until after a 429; 0.0 means none.
    pause_until: float = 0.0

    def advance_pause(self, until: float) -> None:
        """Push the pause deadline no earlier than ``until`` (advance, never stack).

        ``max`` (not addition) keeps near-simultaneous 429s converged on one deadline
        instead of compounding into the far future and stalling the crawl.
        """
        self.pause_until = max(self.pause_until, until)
