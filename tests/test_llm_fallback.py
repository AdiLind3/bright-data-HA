# -*- coding: utf-8 -*-
"""Tests for crawler.llm_fallback — the batched, feature-flagged `other`-bucket classifier.

Written test-first from PLAN_R3_processors section 4 and PRD section 6. The LLM pass runs
only on the accumulated `other` pile, in ONE injected-client call per batch (cost-aware),
then relabels + re-extracts locally with no re-fetch. It is fully graceful: a None client,
an empty batch, or a client that raises all yield {} and never crash the crawl.

No network. A FakeClient mirrors the google-genai surface the implementer codes against:
`client.models.generate_content(...)` returning a response whose `.text` is a JSON list of
{"url", "label"} objects. This fake IS the seam contract the implementer must satisfy.
"""

import json
from pathlib import Path

from crawler.llm_fallback import (
    describe_other,
    classify_other_batch,
    relabel_and_reextract,
)
from crawler.models import ManifestRecord, OtherDescriptor
from crawler.state import State

FIXTURES = Path(__file__).parent / "fixtures"
PNG_BYTES = (FIXTURES / "pixel.png").read_bytes()


# ---------------------------------------------------------------------------
# Fake google-genai client — permissive, call-counting, returns canned labels.
# ---------------------------------------------------------------------------


class _FakeModels:
    """Stands in for `client.models`. Records every generate_content call so a test can
    assert exactly one call per batch, and returns the canned labels as JSON text."""

    def __init__(self, labels_by_url, calls, raises):
        self._labels_by_url = labels_by_url
        self._calls = calls
        self._raises = raises

    def generate_content(self, **kwargs):
        self._calls.append(kwargs)
        if self._raises is not None:
            raise self._raises
        payload = [{"url": url, "label": label} for url, label in self._labels_by_url.items()]

        class _Resp:
            text = json.dumps(payload)

        return _Resp()


class FakeClient:
    """Minimal google-genai-shaped client: `.models.generate_content(...)`. `calls` exposes
    the invocation record so 'one call per batch' is directly assertable."""

    def __init__(self, labels_by_url=None, raises=None):
        self.calls = []
        self.models = _FakeModels(labels_by_url or {}, self.calls, raises)


def _descriptor(url: str) -> OtherDescriptor:
    """A small, valid OtherDescriptor for batch tests (bytes live on disk, not here)."""
    return OtherDescriptor(
        url=url,
        normalized_url=url,
        filename="blob.bin",
        content_type="application/x-unknown",
        ext=".bin",
        magic_signature=None,
        leading_hex="000102",
        size_bytes=3,
        saved_path="other/blob.bin",
    )


# ---------------------------------------------------------------------------
# describe_other — the tiny descriptor built from bytes.
# ---------------------------------------------------------------------------


def test_describe_other_populates_fields_from_bytes():
    """describe_other captures leading_hex (<=256B), exact size, and an optional magic mime."""
    body = PNG_BYTES
    desc = describe_other(
        url="https://x.com/weird",
        filename="weird",
        content_type="application/x-unknown",
        ext="",
        body=body,
        saved_path="other/weird",
    )
    assert isinstance(desc, OtherDescriptor)
    assert desc.leading_hex == body[:256].hex()
    assert desc.size_bytes == len(body)
    assert desc.magic_signature is None or isinstance(desc.magic_signature, str)
    assert desc.url == "https://x.com/weird"


# ---------------------------------------------------------------------------
# relabel_and_reextract — move other/ -> <type>/ and re-extract locally.
# ---------------------------------------------------------------------------


async def test_relabel_moves_file_and_reextracts_locally(tmp_path):
    """A label of 'image' moves the file out of other/ into the images folder, updates the
    record, and re-runs the local image extractor on the on-disk bytes (width/height=1)."""
    url = "https://x.com/mislabeled"
    other_dir = tmp_path / "other"
    other_dir.mkdir(parents=True, exist_ok=True)
    saved = other_dir / "mislabeled"
    saved.write_bytes(PNG_BYTES)  # real PNG bytes hiding in the `other` pile

    record = ManifestRecord(
        url=url,
        normalized_url=url,
        type="other",
        path=str(saved),
        status="saved",
        content_type="application/x-unknown",
        size_bytes=len(PNG_BYTES),
        metadata={},
        links=None,
    )
    records = {url: record}

    await relabel_and_reextract({url: "image"}, records, out_dir=tmp_path, state=State())

    updated = records[url]
    assert updated.type == "image"
    new_path = Path(updated.path)
    assert "other" not in new_path.parts
    assert "images" in new_path.parts
    assert new_path.exists()
    assert updated.metadata["width"] == 1
    assert updated.metadata["height"] == 1


# ---------------------------------------------------------------------------
# classify_other_batch — one injected-client call per batch, returning labels.
# ---------------------------------------------------------------------------


async def test_batch_issues_exactly_one_client_call_and_maps_labels():
    """Three descriptors are classified in a SINGLE client call (batched, not per-asset),
    and the returned dict maps each url to its label."""
    urls = ["https://x.com/a", "https://x.com/b", "https://x.com/c"]
    labels = {"https://x.com/a": "image", "https://x.com/b": "pdf", "https://x.com/c": "other"}
    client = FakeClient(labels_by_url=labels)
    descriptors = [_descriptor(u) for u in urls]

    result = await classify_other_batch(descriptors, client)

    assert len(client.calls) == 1  # one call for the whole batch, not one per descriptor
    assert result == labels


async def test_graceful_off_when_client_is_none():
    """No client at all: return {} and never raise (feature disabled / no key)."""
    result = await classify_other_batch([_descriptor("https://x.com/a")], None)
    assert result == {}


async def test_graceful_off_on_empty_descriptors_does_not_call_client():
    """An empty batch short-circuits: {} returned and the client is never invoked."""
    client = FakeClient(labels_by_url={"unused": "image"})
    result = await classify_other_batch([], client)
    assert result == {}
    assert client.calls == []


async def test_graceful_off_when_client_raises():
    """A client that raises is swallowed: {} returned, assets stay `other`, no crash."""
    client = FakeClient(raises=RuntimeError("genai boom"))
    result = await classify_other_batch([_descriptor("https://x.com/a")], client)
    assert result == {}
