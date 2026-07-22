# -*- coding: utf-8 -*-
"""Test-first for the R4 addition to crawler.state: the visited set.

R4 gives the crawler its dedup ledger by adding ``visited: set[str]`` to ``State``.
The crawler's check-and-add on this set must be a plain *synchronous* membership test
plus ``add`` (no async, no locking) so the "no await between check and add" rule in
CLAUDE.md section 6 can hold. These tests pin exactly that shape.

RED expectation: until R4 adds the field, ``State().visited`` raises AttributeError.
"""

from crawler.state import State


def test_visited_defaults_to_empty_set():
    # A fresh crawl starts with nothing visited.
    state = State()
    assert state.visited == set()


def test_visited_supports_sync_membership_and_add():
    # The dedup key ledger is an ordinary set: synchronous "in" test then add().
    state = State()
    url = "http://site.test/index.html"

    assert url not in state.visited  # check
    state.visited.add(url)  # add (must be plain, synchronous)
    assert url in state.visited


def test_visited_is_per_instance_not_shared():
    # Two crawls must not share a ledger (no mutable default aliasing).
    a = State()
    b = State()
    a.visited.add("http://site.test/a")
    assert "http://site.test/a" not in b.visited
