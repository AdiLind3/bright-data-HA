# -*- coding: utf-8 -*-
"""Shared crawl state. Extended in R4 with the visited set, slug registry, etc.

``pause_until`` is the global 429 back-pressure deadline: the fetcher advances it and
the worker loop throttles until then.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from crawler.models import OtherDescriptor


@dataclass
class State:
    """Mutable state shared across all workers of a single crawl."""

    # Monotonic-clock deadline (seconds) to throttle until after a 429; 0.0 means none.
    pause_until: float = 0.0

    # Dedup ledger: every normalized URL enqueued for crawling. The worker's check-and-add
    # on this set is a plain synchronous membership test + add (no await between them), so
    # a target linked by many parents is enqueued exactly once (CLAUDE.md section 6).
    visited: set[str] = field(default_factory=set)

    # Filename disambiguation registry: every chosen slug is recorded here so a later
    # asset that sanitizes to the same base gets a numeric suffix instead of overwriting.
    used_slugs: set[str] = field(default_factory=set)

    # Descriptors of ``other``-bucket assets awaiting the batched LLM classification pass.
    pending_other: list[OtherDescriptor] = field(default_factory=list)

    def advance_pause(self, until: float) -> None:
        """Advance the pause deadline to ``until`` if later; never stack.

        ``max`` (not addition) keeps near-simultaneous 429s on one deadline instead of
        compounding into the far future and stalling the crawl.
        """
        self.pause_until = max(self.pause_until, until)
