# -*- coding: utf-8 -*-
"""Command-line entry point — wire the crawl together and run it (R4c).

``python -m crawler.cli --seed <url> --out-dir <dir>`` drives one end-to-end crawl: it
builds the direct-HTTP fetch adapter, opens the SQLite store, runs the orchestrator, then
writes ``manifest.json``. Layout under ``--out-dir``::

    <out-dir>/crawler.db            SQLite audit mirror
    <out-dir>/manifest.json         derived manifest
    <out-dir>/output/{html,images,videos,pdfs,other}/   saved assets

Resilience (CLAUDE.md section 6): per-URL failures never fail the process — the crawl
returns 0 with failed rows recorded. Only an unexpected fatal error (e.g. the store cannot
open) logs and returns 1. The optional Gemini fallback degrades to a no-op when the flag is
off or no API key is present; the key is read from the environment and never logged.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import logging
import os
from pathlib import Path

import httpx
from dotenv import find_dotenv, load_dotenv

from crawler.client import fetch_direct
from crawler.crawler import run
from crawler.manifest import write_manifest
from crawler.store import Store

logger = logging.getLogger(__name__)

_DEFAULT_MAX_CONTENT_BYTES = 50 * 1024 * 1024


def build_parser() -> argparse.ArgumentParser:
    """Construct the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="crawler",
        description="Crawl a site from a seed URL, saving classified assets and a manifest.",
    )
    parser.add_argument("--seed", required=True, help="Seed URL to start the crawl from.")
    parser.add_argument("--out-dir", default="./output", help="Output directory (default: ./output).")
    parser.add_argument("--max-depth", type=int, default=5, help="Maximum crawl depth (seed = 0).")
    parser.add_argument("--workers", type=int, default=5, help="Number of concurrent workers.")
    parser.add_argument(
        "--llm-fallback",
        action="store_true",
        default=False,
        help="Enable the Gemini classifier for the 'other' bucket (needs GEMINI_API_KEY).",
    )
    parser.add_argument(
        "--db-path",
        default=None,
        help="SQLite DB path (default: <out-dir>/crawler.db).",
    )
    parser.add_argument(
        "--max-content-bytes",
        type=int,
        default=_DEFAULT_MAX_CONTENT_BYTES,
        help="Skip metadata parsing for bodies larger than this (still saved).",
    )
    parser.add_argument("--log-level", default="INFO", help="Logging level (default: INFO).")
    return parser


def _build_llm_client(enabled: bool):
    """Build the google-genai client when the fallback is on and a key is present, else None.

    Never raises and never logs the key: a disabled flag, a missing key, and a missing
    package all degrade to ``None`` (fallback off) so the crawl runs unchanged (A15).
    """
    if not enabled:
        return None

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        logger.warning("--llm-fallback set but no GEMINI_API_KEY/GOOGLE_API_KEY found; fallback disabled.")
        return None

    try:
        import google.genai as genai
    except ImportError:
        logger.warning("google-genai is not installed; llm fallback disabled.")
        return None

    try:
        client = genai.Client(api_key=api_key)
    except Exception:
        logger.warning("failed to construct google-genai client; llm fallback disabled.", exc_info=True)
        return None

    logger.info("llm fallback enabled (google-genai).")
    return client


async def _run(args: argparse.Namespace, store: Store, content_dir: Path, out_dir: Path, llm_client) -> None:
    """Async body: run the crawl, then write the manifest.

    Opens ONE ``httpx.AsyncClient`` for the whole crawl and binds it into the ``fetch``
    callable handed to ``run`` -- a real crawl of many URLs would otherwise open (and
    close) a fresh client per fetch, exhausting sockets and losing connection pooling.
    """
    async with httpx.AsyncClient() as session:
        fetch = functools.partial(fetch_direct, session=session)
        records = await run(
            seed=args.seed,
            fetch=fetch,
            out_dir=content_dir,
            store=store,
            workers=args.workers,
            max_depth=args.max_depth,
            max_content_bytes=args.max_content_bytes,
            llm_client=llm_client,
        )
    await write_manifest(out_dir, records, base_dir=out_dir)


def main(argv: list[str] | None = None) -> int:
    """Parse args, run one crawl, and return a process exit code (0 = success, 1 = fatal)."""
    args = build_parser().parse_args(argv)

    level = getattr(logging, str(args.log_level).upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    content_dir = out_dir / "output"
    db_path = Path(args.db_path) if args.db_path else out_dir / "crawler.db"

    try:
        # Load a .env file (if any) into os.environ before reading GEMINI_API_KEY /
        # GOOGLE_API_KEY -- never overrides variables already set in the real environment.
        # ``usecwd=True`` searches upward from the current working directory (where a user
        # would run ``python -m crawler.cli`` from) rather than from this module's own
        # install location, which may sit outside the user's project entirely.
        load_dotenv(find_dotenv(usecwd=True))
        llm_client = _build_llm_client(args.llm_fallback)
        store = Store(db_path)
        try:
            asyncio.run(_run(args, store, content_dir, out_dir, llm_client))
        finally:
            store.close()
        logger.info("crawl complete: %s", out_dir)
        return 0
    except Exception:
        # A fatal, non-per-URL failure (e.g. the store cannot open): log and exit non-zero.
        logger.exception("fatal crawler error")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
