# -*- coding: utf-8 -*-
"""Batched, feature-flagged classifier for the ``other`` bucket (PRD section 6).

Assets that ``content.classify`` cannot place land in ``other/``. This module runs an
OPTIONAL, cost-aware pass over that pile: one few-shot ``google-genai`` call per batch (not
per asset), then a local relabel + re-extract with no re-fetch. The whole thing is graceful:
a ``None`` client, an empty batch, or a client that raises all yield ``{}`` and leave assets
as ``other`` -- the crawl is fully correct with the fallback off.

Import note: this module imports the processors' folder map and extractors LOCALLY inside
``relabel_and_reextract`` (never at module top) so ``processors`` can import ``describe_other``
from here at its module top without a circular import.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from crawler.content import guess_mime
from crawler.models import ManifestRecord, OtherDescriptor
from crawler.state import State
from crawler.urls import normalize

logger = logging.getLogger(__name__)

# One few-shot structured call per this many `other` assets (plus a final flush). R4 owns
# the trigger; this constant only bounds the batch size for cost control.
LLM_BATCH_SIZE = 10

# Worked descriptor->label examples that anchor the model's output format and label set.
_DEFAULT_FEW_SHOT = [
    {
        "input": {
            "url": "https://example.com/report",
            "content_type": "application/octet-stream",
            "ext": ".bin",
            "leading_hex": "255044462d312e34",
            "magic_signature": "application/pdf",
        },
        "label": "pdf",
    },
    {
        "input": {
            "url": "https://example.com/banner",
            "content_type": "application/octet-stream",
            "ext": ".bin",
            "leading_hex": "89504e470d0a1a0a",
            "magic_signature": "image/png",
        },
        "label": "image",
    },
]

_VALID_LABELS = frozenset({"html", "image", "video", "pdf", "other"})


def describe_other(
    url: str,
    filename: str,
    content_type: str,
    ext: str,
    body: bytes,
    saved_path: str,
) -> OtherDescriptor:
    """Build the immutable descriptor of an ``other`` asset from its bytes. Pure, no IO."""
    leading_hex = body[:256].hex()
    magic_signature = guess_mime(body)
    return OtherDescriptor(
        url=url,
        normalized_url=normalize(url),
        filename=filename,
        content_type=content_type,
        ext=ext,
        magic_signature=magic_signature,
        leading_hex=leading_hex,
        size_bytes=len(body),
        saved_path=saved_path,
    )


async def classify_other_batch(
    descriptors: list[OtherDescriptor],
    client,
    *,
    few_shot=_DEFAULT_FEW_SHOT,
) -> dict[str, str]:
    """Classify a batch of ``other`` descriptors in ONE injected-client call.

    Returns ``{url: label}``. Degrades to ``{}`` (never raises, never logs the key) when the
    client is ``None``, the batch is empty, or the call/parse fails -- so a disabled fallback,
    a missing key, and an API error are indistinguishable no-ops that leave assets ``other``.
    """
    if client is None or not descriptors:
        return {}

    prompt = _build_prompt(descriptors, few_shot)
    try:
        response = await asyncio.to_thread(
            client.models.generate_content,
            model="gemini-3.5-flash",
            contents=prompt,
        )
        payload = json.loads(response.text)
        labels: dict[str, str] = {}
        for entry in payload:
            label = entry.get("label")
            url = entry.get("url")
            if url is not None and label in _VALID_LABELS:
                labels[url] = label
        logger.info("llm batch classified %d/%d other assets", len(labels), len(descriptors))
        return labels
    except Exception:
        logger.warning("llm batch classification failed; leaving %d assets as other", len(descriptors))
        return {}


def _build_prompt(descriptors: list[OtherDescriptor], few_shot) -> str:
    """One structured few-shot prompt over the whole batch. Asks for a JSON array of
    ``{"url","label"}`` where label is one of html/image/video/pdf/other."""
    items = [
        {
            "url": d.url,
            "content_type": d.content_type,
            "ext": d.ext,
            "leading_hex": d.leading_hex[:64],
            "magic_signature": d.magic_signature,
        }
        for d in descriptors
    ]
    return (
        "You classify web assets whose type could not be determined locally.\n"
        "For each asset, use its content_type, file extension, leading hex bytes, and "
        "sniffed magic signature to choose exactly one label from: "
        "html, image, video, pdf, other.\n"
        "Respond with ONLY a JSON array of objects {\"url\": ..., \"label\": ...}, one per "
        "input asset, no prose.\n\n"
        "Examples:\n"
        f"{json.dumps(few_shot, ensure_ascii=False)}\n\n"
        "Assets to classify:\n"
        f"{json.dumps(items, ensure_ascii=False)}"
    )


async def relabel_and_reextract(
    labels: dict[str, str],
    records: dict[str, ManifestRecord],
    out_dir: Path,
    state: State,
) -> None:
    """Apply LLM labels: move each relabeled asset out of ``other/`` into its type folder and
    re-run the local extractor on the on-disk bytes (no re-fetch). Each asset is isolated in
    a try/except -- a failure is logged and the asset is left ``other``; the pass never raises.
    """
    # Local import keeps processors <- llm_fallback one-directional (no import cycle): the
    # folder map and extractors have their single home in processors.
    from crawler import processors

    for url, label in labels.items():
        if label == "other" or url not in records:
            continue
        record = records[url]
        # Idempotency guard: an asset already relabeled (its bytes moved out of other/)
        # must not be moved again -- a second pass with the same labels would try to move
        # a file that is no longer there and raise. Only assets still in `other` are moved.
        if record.type != "other":
            continue
        norm = normalize(url)
        try:
            folder = processors.FOLDER_MAP[label]
            old_path = Path(record.path)
            new_dir = out_dir / folder
            new_path = new_dir / old_path.name
            await asyncio.to_thread(_move_file, old_path, new_dir, new_path)

            record.type = label
            record.path = str(new_path)
            body = await asyncio.to_thread(new_path.read_bytes)
            record.metadata = await _reextract(processors, label, body, str(new_path))
            logger.info("relabeled %s: other -> %s (%s)", norm, label, new_path)
        except Exception:
            logger.warning("relabel failed for %s; leaving as other", norm, exc_info=True)


def _move_file(old_path: Path, new_dir: Path, new_path: Path) -> None:
    """Create the destination folder and move the file. Runs off-loop via ``to_thread``."""
    new_dir.mkdir(parents=True, exist_ok=True)
    old_path.replace(new_path)


async def _reextract(processors, label: str, body: bytes, saved_path: str) -> dict:
    """Re-run the processors' local extractor for ``label`` on the on-disk bytes. Reuses the
    single-home extractors (DRY) rather than duplicating extraction logic."""
    if label == "image":
        return await asyncio.to_thread(processors._image_meta, body)
    if label == "pdf":
        return await asyncio.to_thread(processors._pdf_meta, body)
    if label == "video":
        return await asyncio.to_thread(processors._video_meta, saved_path, len(body))
    if label == "html":
        title, links = await asyncio.to_thread(processors._html_meta, body)
        return {"title": title, "link_count": len(links)}
    return {}
