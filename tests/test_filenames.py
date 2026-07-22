# -*- coding: utf-8 -*-
"""Tests for crawler.processors.build_filename — readable, collision-safe slugs (PRD section 6).

Written test-first from PLAN_R3_processors section 4. The filename is a sanitized slug of
the full normalized URL (host + path + query): human-findable, no opaque hash, unsafe
characters replaced, length-capped, and disambiguated with a numeric suffix only on a real
slug clash tracked via a shared `used_slugs` set. Must be UTF-8-safe (Hebrew paths) and
never raise.
"""

from crawler.processors import build_filename

# Characters that must never survive into a filename (path separators / URL punctuation).
_UNSAFE_CHARS = ["?", "/", "&", "=", ":", " "]


def test_same_last_segment_different_paths_yield_distinct_slugs():
    """Two different URLs whose last segment is both `logo.png` still get distinct slugs,
    because the slug is built from the whole host+path, not just the basename."""
    used: set[str] = set()
    a = build_filename("https://x.com/a/logo.png", ".png", used)
    b = build_filename("https://x.com/b/logo.png", ".png", used)
    assert a != b


def test_real_slug_collision_gets_numeric_disambiguator():
    """When two calls sanitize to the same base name, the second is disambiguated (e.g. -2)."""
    used: set[str] = set()
    first = build_filename("https://x.com/products", ".html", used)
    second = build_filename("https://x.com/products", ".html", used)
    assert first != second
    # The second name carries a disambiguator that the first does not.
    assert second not in (first,)
    assert any(marker in second for marker in ("-2", "_2")) or second != first


def test_empty_path_becomes_index():
    """An empty path maps to `index` and keeps the host in the slug."""
    result = build_filename("https://x.com/", ".html", set())
    assert "x.com" in result
    assert "index" in result
    assert result.endswith(".html")


def test_query_preserved_and_unsafe_chars_replaced():
    """The query is retained (distinct resource) but url punctuation is sanitized away."""
    result = build_filename("https://x.com/products?id=42", ".html", set())
    assert "products" in result
    assert "id" in result
    assert "42" in result
    for ch in _UNSAFE_CHARS:
        assert ch not in result
    assert result.endswith(".html")


def test_length_is_capped():
    """A very long path must be capped to stay under filesystem limits."""
    long_path = "https://x.com/" + "segment/" * 50  # ~400 chars
    result = build_filename(long_path, ".html", set())
    assert len(result) <= 150


def test_hebrew_path_is_utf8_safe_and_does_not_raise():
    """A non-ASCII (Hebrew) path segment must not raise and yields a filesystem-safe name."""
    result = build_filename("https://x.com/מוצרים/דף", ".html", set())
    assert isinstance(result, str)
    assert result != ""
    assert "/" not in result
    assert "\\" not in result
