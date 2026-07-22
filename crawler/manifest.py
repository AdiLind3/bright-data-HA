# -*- coding: utf-8 -*-
"""Manifest derivation — turn the crawl's records into ``manifest.json`` (R4c).

Single responsibility: shape the collected ``ManifestRecord`` rows into the serializable
``manifest.json`` document and write it. ``build_manifest`` is a pure function (rows in,
dict out) so it is trivially unit-testable; ``write_manifest`` is the thin IO wrapper that
offloads the blocking file write via ``asyncio.to_thread``.

Why the records list, not the SQLite store, is the source of truth here: the store persists
metadata values as **strings** (``str(value)`` in ``store._mark_saved_sync``), which would
turn ``link_count``/``width``/``height``/``page_count`` into ``"15"`` and lose the numeric
types the manifest must carry. The in-memory ``ManifestRecord`` objects keep those types, so
the manifest is derived from them; the store remains the durable audit/db mirror.

Paths are rewritten **relative to the run's out-dir** (``base_dir``) with forward slashes, so
a record reads ``"output/html/index.html"`` regardless of OS — portable and directly joinable
against the out-dir by any consumer.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def build_manifest(rows: list[dict], *, base_dir: Path) -> dict:
    """Build the manifest document from serialized record dicts (pure, no IO).

    Each row is a ``ManifestRecord.to_dict()`` mapping. Returns
    ``{"records": [...], "summary": {...}}`` where every record's ``path`` is made relative
    to ``base_dir`` (forward slashes). Failed rows keep an empty ``path``.
    """
    records: list[dict] = []
    by_status: dict[str, int] = {}
    by_type: dict[str, int] = {}

    for row in rows:
        record = {
            "normalized_url": row["normalized_url"],
            "url": row["url"],
            "status": row["status"],
            "type": row["type"],
            "path": _relative_path(row.get("path", ""), base_dir),
            "content_type": row.get("content_type", ""),
            "size_bytes": row.get("size_bytes", 0),
            "metadata": row.get("metadata", {}),
        }
        records.append(record)
        by_status[record["status"]] = by_status.get(record["status"], 0) + 1
        by_type[record["type"]] = by_type.get(record["type"], 0) + 1

    return {
        "records": records,
        "summary": {
            "total": len(records),
            "by_status": by_status,
            "by_type": by_type,
        },
    }


def _relative_path(path: str, base_dir: Path) -> str:
    """Render an on-disk path relative to ``base_dir`` with forward slashes.

    Empty paths (failed rows) pass through as ``""``. A path on a different drive than
    ``base_dir`` (Windows ``relpath`` raises ``ValueError``) falls back to the original.
    """
    if not path:
        return ""
    try:
        rel = os.path.relpath(path, base_dir)
    except ValueError:
        rel = path
    return rel.replace("\\", "/")


async def write_manifest(out_dir: Path, records, *, base_dir: Path) -> None:
    """Serialize ``records`` to ``out_dir/manifest.json`` (UTF-8, indented).

    ``records`` is the ``list[ManifestRecord]`` returned by ``crawler.run``. The blocking
    write is offloaded via ``asyncio.to_thread``; ``ensure_ascii=False`` preserves non-ASCII
    (e.g. Hebrew) titles.
    """
    rows = [record.to_dict() for record in records]
    data = build_manifest(rows, base_dir=base_dir)
    await asyncio.to_thread(_write_json, out_dir / "manifest.json", data)
    logger.info("wrote manifest with %d records to %s", len(rows), out_dir / "manifest.json")


def _write_json(path: Path, data: dict) -> None:
    """Write ``data`` as pretty JSON. Runs off-loop via ``to_thread``."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
