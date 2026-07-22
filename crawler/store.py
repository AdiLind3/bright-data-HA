# -*- coding: utf-8 -*-
"""SQLite write-through persistence for the crawl (PLAN_Rdb_store.md).

``Store`` mirrors the crawl into a local ``crawler.db`` SQLite file: what is pending, what
was saved (with per-file metadata), and what failed and why. It is a **write-through audit
layer**, NOT the dedup gate -- the authoritative dedup key stays the in-memory synchronous
``visited`` set in ``crawler.py``; the store is written only *after* the set-add, off the hot
path.

Design rules honored here (CLAUDE.md sections 1/6):
- Single Responsibility: this module owns only SQL + the ``asyncio.to_thread`` offload. It does
  not decide dedup and does not run parsers.
- Blocking IO off the loop: ``sqlite3`` is blocking, so every write funnels the actual SQL work
  through ``asyncio.to_thread`` onto one shared connection guarded by a ``threading.Lock``.
- Resilience (A16): a write failure is logged at WARNING and swallowed -- a broken DB must never
  crash a URL. Reads (``read_records``) run only at end-of-run and are allowed to raise.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import sqlite3
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS urls (
    normalized_url TEXT PRIMARY KEY,
    url            TEXT,
    status         TEXT,
    http_status    INTEGER,
    reason         TEXT,
    depth          INTEGER,
    content_type   TEXT,
    type           TEXT,
    path           TEXT,
    size_bytes     INTEGER,
    updated_at     TEXT
);
CREATE TABLE IF NOT EXISTS metadata (
    normalized_url TEXT,
    key            TEXT,
    value          TEXT,
    PRIMARY KEY (normalized_url, key)
);
CREATE VIEW IF NOT EXISTS records AS SELECT * FROM urls;
"""


class Store:
    """A write-through SQLite mirror of the crawl over a single ``crawler.db`` file."""

    def __init__(self, db_path: Path):
        # check_same_thread=False: workers write from asyncio.to_thread worker threads, so the
        # connection is legitimately touched by threads other than the one that opened it. A
        # single lock (below) serializes every access, so this stays safe.
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        logger.info("store opened at %s", db_path)

    @staticmethod
    def _now() -> str:
        """ISO-8601 UTC timestamp for the ``updated_at`` column."""
        return datetime.datetime.now(datetime.timezone.utc).isoformat()

    # ---------------------------------------------------------------- write methods

    async def upsert_pending(self, normalized_url: str, url: str, depth: int) -> None:
        """Insert a 'pending' row if absent; never clobber an existing (saved/failed) status.

        A re-dequeue of the same URL must not reset a row already marked saved/failed, so this
        is INSERT OR IGNORE keyed on the ``normalized_url`` primary key.
        """
        await self._write(self._upsert_pending_sync, normalized_url, url, depth)

    async def mark_saved(self, record) -> None:
        """Flip the row to 'saved' with type/path/size/content_type and fan metadata out to rows."""
        await self._write(self._mark_saved_sync, record)

    async def mark_failed(self, record) -> None:
        """Flip the row to 'failed', lifting reason/http_status out of ``record.metadata``."""
        await self._write(self._mark_failed_sync, record)

    async def _write(self, sync_fn, *args) -> None:
        """Run a blocking write helper via ``to_thread``; log+swallow any failure (A16)."""
        try:
            await asyncio.to_thread(sync_fn, *args)
        except Exception:
            # A broken store must never crash a URL: log the key and carry on.
            key = args[0] if args else "?"
            logger.warning("store write failed for %s", key, exc_info=True)

    # ------------------------------------------------------------ sync SQL helpers
    # Each guards the shared connection with the lock (sqlite3 + multiple worker threads).

    def _upsert_pending_sync(self, normalized_url: str, url: str, depth: int) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO urls (normalized_url, url, status, depth, updated_at)
                VALUES (?, ?, 'pending', ?, ?)
                ON CONFLICT(normalized_url) DO NOTHING
                """,
                (normalized_url, url, depth, self._now()),
            )
            self._conn.commit()

    def _mark_saved_sync(self, record) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO urls (
                    normalized_url, url, status, http_status, depth,
                    content_type, type, path, size_bytes, updated_at
                )
                VALUES (?, ?, 'saved', 200, NULL, ?, ?, ?, ?, ?)
                ON CONFLICT(normalized_url) DO UPDATE SET
                    url = excluded.url,
                    status = 'saved',
                    http_status = 200,
                    content_type = excluded.content_type,
                    type = excluded.type,
                    path = excluded.path,
                    size_bytes = excluded.size_bytes,
                    updated_at = excluded.updated_at
                """,
                (
                    record.normalized_url,
                    record.url,
                    record.content_type,
                    record.type,
                    record.path,
                    record.size_bytes,
                    self._now(),
                ),
            )
            for key, value in (record.metadata or {}).items():
                self._conn.execute(
                    "INSERT OR REPLACE INTO metadata (normalized_url, key, value) VALUES (?, ?, ?)",
                    (record.normalized_url, key, None if value is None else str(value)),
                )
            self._conn.commit()

    def _mark_failed_sync(self, record) -> None:
        meta = record.metadata or {}
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO urls (
                    normalized_url, url, status, http_status, reason, updated_at
                )
                VALUES (?, ?, 'failed', ?, ?, ?)
                ON CONFLICT(normalized_url) DO UPDATE SET
                    url = excluded.url,
                    status = 'failed',
                    http_status = excluded.http_status,
                    reason = excluded.reason,
                    updated_at = excluded.updated_at
                """,
                (
                    record.normalized_url,
                    record.url,
                    meta.get("http_status"),
                    meta.get("reason"),
                    self._now(),
                ),
            )
            self._conn.commit()

    # ---------------------------------------------------------------- read (end-of-run)

    async def read_records(self) -> list[dict]:
        """Return one dict per ``urls`` row with its ``metadata`` dict reconstructed.

        Runs once at end-of-run for manifest derivation, so -- unlike the writes -- it is allowed
        to raise rather than swallow.
        """
        return await asyncio.to_thread(self._read_records_sync)

    def _read_records_sync(self) -> list[dict]:
        with self._lock:
            old_row_factory = self._conn.row_factory
            try:
                self._conn.row_factory = sqlite3.Row
                url_rows = self._conn.execute("SELECT * FROM urls").fetchall()
                meta_rows = self._conn.execute(
                    "SELECT normalized_url, key, value FROM metadata"
                ).fetchall()
            finally:
                self._conn.row_factory = old_row_factory

        metadata_by_url: dict[str, dict] = {}
        for r in meta_rows:
            metadata_by_url.setdefault(r["normalized_url"], {})[r["key"]] = r["value"]

        records = []
        for r in url_rows:
            row = dict(r)
            row["metadata"] = metadata_by_url.get(r["normalized_url"], {})
            records.append(row)
        return records

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()
        logger.info("store closed")
