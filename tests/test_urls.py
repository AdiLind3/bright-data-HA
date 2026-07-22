# -*- coding: utf-8 -*-
"""Tests for crawler.urls — the pure dedup core (normalize + same_domain).

Written test-first from PRD section 5 and PLAN_R1 section 3, before any
implementation exists. These are pure synchronous functions: no async, no IO,
no network. Each test names the behavior it pins and cites its PLAN_R1 case.
"""

from urllib.parse import urlsplit

import pytest

from crawler.urls import normalize, same_domain


# ---------------------------------------------------------------------------
# normalize
# ---------------------------------------------------------------------------


def test_normalize_strips_fragment():
    # PLAN_R1 case 1: the #fragment is client-side and never changes the bytes.
    assert normalize("http://x.com/a#frag") == "http://x.com/a"


def test_normalize_preserves_trailing_slash_as_distinct():
    # PLAN_R1 case 2: /a and /a/ are distinct resources; do not collapse.
    assert normalize("http://x.com/a") != normalize("http://x.com/a/")


def test_normalize_lowercases_host_but_preserves_path_case():
    # PLAN_R1 case 3: host is case-insensitive; path is not.
    result = normalize("http://X.COM/A")
    parts = urlsplit(result)
    assert parts.hostname == "x.com"
    assert parts.path == "/A"


def test_normalize_lowercases_scheme():
    # PLAN_R1 case 4: scheme is case-insensitive.
    result = normalize("HTTP://x.com")
    assert result.startswith("http://")


def test_normalize_preserves_query_verbatim():
    # PLAN_R1 case 5: keep the query exactly — no sorting, no dropping params.
    result = normalize("http://x.com/p?b=2&a=1")
    assert result == "http://x.com/p?b=2&a=1"


def test_normalize_resolves_relative_against_base():
    # PLAN_R1 case 6: relative link resolves against the page it was found on.
    assert normalize("../c", base="http://x.com/a/b") == "http://x.com/c"


def test_normalize_absolute_url_ignores_base():
    # PLAN_R1 case 7: an absolute url is not rewritten by base.
    assert (
        normalize("http://y.com/z", base="http://x.com") == "http://y.com/z"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://x.com/a#frag",
        "http://x.com/a",
        "http://x.com/a/",
        "http://X.COM/A",
        "HTTP://x.com",
        "http://x.com/p?b=2&a=1",
        "http://x.com",
    ],
)
def test_normalize_is_idempotent(url):
    # PLAN_R1 case 8: normalize must be a fixed point, or one resource gets two keys.
    once = normalize(url)
    assert normalize(once) == once


def test_normalize_empty_path_preserved_no_forced_slash():
    # PLAN_R1 case 9 (PINNED DECISION): empty path stays empty; no trailing slash forced.
    assert normalize("http://x.com") == "http://x.com"


# ---------------------------------------------------------------------------
# same_domain
# ---------------------------------------------------------------------------


def test_same_domain_exact_host_true():
    # PLAN_R1 case 10: identical host is on-domain.
    assert same_domain("http://x.com/a", "http://x.com") is True


def test_same_domain_subdomain_rejected():
    # PLAN_R1 case 11: exact-host rule — www.x.com is a different site from x.com.
    assert same_domain("http://www.x.com/a", "http://x.com") is False


def test_same_domain_different_host_false():
    # PLAN_R1 case 12: a wholly different host is off-domain.
    assert same_domain("http://y.com", "http://x.com") is False


def test_same_domain_host_casing_robust():
    # PLAN_R1 case 13: comparison is case-insensitive on host for both sides.
    assert same_domain("http://X.com", "http://x.COM") is True


def test_same_domain_ignores_path_and_query():
    # PLAN_R1 case 14: only host decides membership; path/query are irrelevant.
    assert (
        same_domain(
            "http://x.com/deep/nested/path?q=1&z=9#frag", "http://x.com/other?a=b"
        )
        is True
    )
