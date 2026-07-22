# -*- coding: utf-8 -*-
"""Pure URL functions: the single source of truth for the dedup key and crawl boundary.

`normalize` produces the dedup key; `same_domain` derives its hosts from it, so host
casing is defined in one place. No IO, no async.
"""

from urllib.parse import urljoin, urlsplit, urlunsplit


def normalize(url: str, base: str | None = None) -> str:
    """Canonicalize `url` into the dedup key used by both the visited-check and same_domain.

    If `base` is given, resolve a relative `url` against it. Lowercase scheme and host,
    strip the fragment, keep the query, and leave the trailing slash untouched (/a != /a/).
    Returns the normalized absolute URL.
    """
    # urljoin leaves an already-absolute url unchanged, so absolute urls ignore base.
    if base is not None:
        url = urljoin(base, url)

    parts = urlsplit(url)

    # Lowercase scheme and host only. netloc.lower() is correct for all in-scope input:
    # hosts are case-insensitive, ports are digits, IPv6 literals are already lowercased.
    # Userinfo is the only case it would alter, and is out of scope (a crawler never
    # follows credential-bearing links). Path and query keep their case.
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()

    # Drop the fragment; keep path and query verbatim. An empty path stays empty
    # because urlunsplit does not synthesize a trailing slash.
    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


def _host(url: str) -> str:
    """The lowercased host of `url`, derived through `normalize` (single source of truth)."""
    return urlsplit(normalize(url)).netloc


def same_domain(url: str, seed: str) -> bool:
    """True iff `url` and `seed` share the same host — exact match, no subdomain folding."""
    return _host(url) == _host(seed)
