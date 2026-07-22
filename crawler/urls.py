# -*- coding: utf-8 -*-
"""Pure URL core: the single source of truth for the dedup key and crawl boundary.

Two pure stdlib functions — no IO, no async. `normalize` is the ONLY producer of
the dedup key; `same_domain` derives its hosts from `normalize` so host casing has
a single source of truth and cannot drift.
"""

from urllib.parse import urljoin, urlsplit, urlunsplit


def normalize(url: str, base: str | None = None) -> str:
    """Canonicalize `url` into the single dedup key.

    One job: produce the string used for BOTH the visited-check and same_domain.
    - If `base` is given, resolve a relative `url` against it (absolute URLs
      ignore base).
    - Lowercase scheme and host; strip the fragment (#...); keep the query as-is;
      leave the trailing slash untouched (/a != /a/).
    Returns the normalized absolute URL.
    """
    # Resolve relative -> absolute first; urljoin leaves an already-absolute url
    # unchanged, so absolute urls correctly ignore base.
    if base is not None:
        url = urljoin(base, url)

    parts = urlsplit(url)

    # Lowercase scheme and host ONLY. For every in-scope input a straight
    # netloc.lower() is exactly right: hosts are case-insensitive, ports are
    # digits (no-op), and IPv6 literals are canonically lowercased. Userinfo
    # (user:pass@) is the sole case .lower() would alter, and it is out of scope
    # per PLAN_R1 section 1 (a crawler never follows credential-bearing links).
    # This is preferred over rebuilding from parts.hostname, which strips IPv6
    # brackets and drops the port/userinfo — more code and new bugs for a case
    # that cannot occur. Path/query case is left untouched.
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()

    # Strip the fragment (empty string); keep path and query verbatim. An empty
    # path stays empty because urlunsplit does not synthesize a trailing slash.
    return urlunsplit((scheme, netloc, parts.path, parts.query, ""))


def _host(url: str) -> str:
    """The lowercased host of `url`, derived through `normalize` (single source of truth)."""
    return urlsplit(normalize(url)).netloc


def same_domain(url: str, seed: str) -> bool:
    """True iff `url`'s host exactly equals `seed`'s host (both normalized, lowercased).

    One job: the crawl-boundary predicate. Exact host match — no subdomain folding.
    """
    return _host(url) == _host(seed)
