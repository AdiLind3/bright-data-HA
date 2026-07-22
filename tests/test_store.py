# -*- coding: utf-8 -*-
"""Tests for crawler.store.Store -- the R4 SQLite write-through audit store.

Written test-first (CLAUDE.md sections 2/3) from PLAN_Rdb_store.md and the R4 wiring in
crawler.crawler (the worker calls ``await store.upsert_pending(...)`` at dequeue,
``await store.mark_saved(record)`` on success, ``await store.mark_failed(record)`` on failure).

The store is a persistent, write-through mirror -- NOT the dedup gate (that stays the in-memory
synchronous ``visited`` set). So these tests never exercise dedup; they pin down the schema,
the pending -> saved/failed transitions, the metadata fan-out/reconstruction, the blocking-IO
offload contract (every write via ``asyncio.to_thread``), and the swallow-on-failure resilience
contract (A16: a broken store logs a warning and never raises out of a write).

Schema under test (two tables + a view so the e2e harness's ``SELECT * FROM records`` works):
  urls(normalized_url PK, url, status, http_status, reason, depth, content_type, type, path,
       size_bytes, updated_at)
  metadata(normalized_url, key, value, PK(normalized_url, key))
  records = VIEW: SELECT * FROM urls

These are async tests (pytest-asyncio asyncio_mode=auto). The DB is a per-test temp file under
tmp_path, so every test is hermetic and touches no network.
"""

import asyncio
import logging
import sqlite3

import pytest

from crawler.models import ManifestRecord
from crawler.store import Store


# --------------------------------------------------------------------------- helpers


def _open_raw(db_path):
    """A fresh read-only-ish sqlite3 connection to inspect what the store persisted.

    Deliberately a *separate* connection from the store's own: it proves the store committed
    its writes (an uncommitted write would be invisible across connections)."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _saved_record(url="https://x.com/a.html", metadata=None):
    """A successful ManifestRecord as ``process`` would hand to ``mark_saved``."""
    return ManifestRecord(
        url=url,
        normalized_url=url,
        type="html",
        path="output/html/a.html",
        status="saved",
        content_type="text/html",
        size_bytes=1234,
        metadata=metadata if metadata is not None else {"title": "T", "link_count": 3},
    )


def _failed_record(url="https://x.com/missing"):
    """A failed ManifestRecord as the worker builds it for ``mark_failed``."""
    return ManifestRecord(
        url=url,
        normalized_url=url,
        type="other",
        path="",
        status="failed",
        content_type="",
        size_bytes=0,
        metadata={"reason": "permanent:404", "http_status": 404},
    )


# ------------------------------------------------------------------------------ tests


async def test_schema_created_with_records_view(tmp_path):
    """Constructing the Store creates a queryable ``records`` view (0 rows) + urls/metadata tables."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        conn = _open_raw(db_path)
        try:
            # The e2e harness reads `SELECT * FROM records`; it must succeed and start empty.
            rows = conn.execute("SELECT * FROM records").fetchall()
            assert rows == []

            names = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE name IN ('urls','metadata','records')"
                ).fetchall()
            }
            assert {"urls", "metadata", "records"} <= names
        finally:
            conn.close()
    finally:
        store.close()


async def test_upsert_pending_writes_pending_row(tmp_path):
    """After upsert_pending the row exists with status='pending' and the given depth."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        await store.upsert_pending("https://x.com/p", "https://x.com/p", depth=1)

        conn = _open_raw(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM records WHERE normalized_url = ?", ("https://x.com/p",)
            ).fetchone()
            assert row is not None
            assert row["status"] == "pending"
            assert row["depth"] == 1
        finally:
            conn.close()
    finally:
        store.close()


async def test_mark_saved_sets_row_and_fans_out_metadata(tmp_path):
    """mark_saved flips the row to 'saved' with type/path/size/content_type, and writes metadata rows."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        record = _saved_record(metadata={"title": "T", "link_count": 3})
        await store.upsert_pending(record.normalized_url, record.url, depth=1)
        await store.mark_saved(record)

        conn = _open_raw(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM records WHERE normalized_url = ?", (record.normalized_url,)
            ).fetchone()
            assert row["status"] == "saved"
            assert row["type"] == "html"
            assert row["path"] == "output/html/a.html"
            assert row["size_bytes"] == 1234
            assert row["content_type"] == "text/html"

            meta = {
                r["key"]: r["value"]
                for r in conn.execute(
                    "SELECT key, value FROM metadata WHERE normalized_url = ?",
                    (record.normalized_url,),
                ).fetchall()
            }
            # Values are stringified in the metadata table.
            assert meta["title"] == "T"
            assert meta["link_count"] == "3"
        finally:
            conn.close()
    finally:
        store.close()


async def test_mark_failed_records_reason_and_http_status(tmp_path):
    """mark_failed pulls reason/http_status out of record.metadata into the row's own columns."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        record = _failed_record()
        await store.mark_failed(record)

        conn = _open_raw(db_path)
        try:
            row = conn.execute(
                "SELECT * FROM records WHERE normalized_url = ?", (record.normalized_url,)
            ).fetchone()
            assert row["status"] == "failed"
            assert row["reason"] == "permanent:404"
            assert row["http_status"] == 404
        finally:
            conn.close()
    finally:
        store.close()


async def test_writes_are_offloaded_via_to_thread(tmp_path, monkeypatch):
    """The blocking sqlite3 work is dispatched through asyncio.to_thread, never run inline on the loop."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        # The write methods must be actual coroutine functions (awaitable seam).
        assert asyncio.iscoroutinefunction(store.upsert_pending)
        assert asyncio.iscoroutinefunction(store.mark_saved)
        assert asyncio.iscoroutinefunction(store.mark_failed)

        real_to_thread = asyncio.to_thread
        calls = []

        async def counting_to_thread(func, *args, **kwargs):
            calls.append(func)
            return await real_to_thread(func, *args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", counting_to_thread)

        await store.upsert_pending("https://x.com/p", "https://x.com/p", depth=0)

        # The offload happened: to_thread carried the blocking work at least once.
        assert calls, "upsert_pending must dispatch its sqlite3 work via asyncio.to_thread"
    finally:
        store.close()


async def test_write_failure_is_swallowed_and_logged(tmp_path, caplog):
    """A16: a forced DB write failure is logged (WARNING) and does NOT raise out of a write method."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    # Close the store first so the underlying connection is dead -> every write now fails.
    store.close()

    with caplog.at_level(logging.WARNING):
        # Neither call may raise: a broken store must never crash a URL.
        await store.upsert_pending("https://x.com/p", "https://x.com/p", depth=0)
        await store.mark_saved(_saved_record())

    assert any(r.levelno >= logging.WARNING for r in caplog.records), (
        "a swallowed write failure must emit a WARNING"
    )


async def test_read_records_reconstructs_metadata(tmp_path):
    """A17: read_records returns one dict per row, each with its metadata dict reconstructed."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        r1 = _saved_record(url="https://x.com/one.html", metadata={"title": "One", "link_count": 1})
        r2 = _saved_record(url="https://x.com/two.html", metadata={"title": "Two", "link_count": 2})
        for rec in (r1, r2):
            await store.upsert_pending(rec.normalized_url, rec.url, depth=0)
            await store.mark_saved(rec)

        rows = await store.read_records()
        assert len(rows) == 2

        by_url = {row["normalized_url"]: row for row in rows}
        assert by_url["https://x.com/one.html"]["metadata"]["title"] == "One"
        assert by_url["https://x.com/two.html"]["metadata"]["title"] == "Two"
    finally:
        store.close()


async def test_read_records_restores_row_factory_after_failure(tmp_path):
    """Regression for the Gemini-review finding: ``_read_records_sync`` sets
    ``self._conn.row_factory = sqlite3.Row``, runs two SELECTs, then resets it to ``None``
    -- but only on the success path. If the second SELECT raises, the reset line is never
    reached and the shared connection is left permanently in ``sqlite3.Row`` mode, which
    would corrupt any later plain-tuple read on that same connection (a store write helper
    calling ``.execute(...).fetchone()`` and indexing by position, for instance).

    We induce a genuine mid-method failure (rather than reaching too deep into private
    internals) by dropping the ``metadata`` table before calling ``read_records()``: the
    first SELECT (``urls``) still succeeds, the second (``metadata``) then raises
    ``sqlite3.OperationalError``, exactly the "raises partway through" shape the finding
    describes.
    """
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        original_row_factory = store._conn.row_factory
        assert original_row_factory is None  # sanity: a fresh connection starts plain

        store._conn.execute("DROP TABLE metadata")
        store._conn.commit()

        with pytest.raises(sqlite3.OperationalError):
            await store.read_records()

        assert store._conn.row_factory == original_row_factory, (
            "row_factory must be restored after a failed read, not left as sqlite3.Row"
        )

        # A later plain-tuple read on the same connection must not be corrupted by a
        # leaked sqlite3.Row factory.
        row = store._conn.execute("SELECT COUNT(*) FROM urls").fetchone()
        assert row == (0,)
        assert not isinstance(row, sqlite3.Row)
    finally:
        store.close()


async def test_upsert_is_idempotent_on_normalized_url(tmp_path):
    """A4: the PK on normalized_url means repeated upsert + save yield exactly one row, not dupes."""
    db_path = tmp_path / "crawler.db"
    store = Store(db_path)
    try:
        nurl = "https://x.com/dup.html"
        await store.upsert_pending(nurl, nurl, depth=0)
        await store.upsert_pending(nurl, nurl, depth=0)
        await store.mark_saved(_saved_record(url=nurl))

        conn = _open_raw(db_path)
        try:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM records WHERE normalized_url = ?", (nurl,)
            ).fetchone()["n"]
            assert count == 1
        finally:
            conn.close()
    finally:
        store.close()
