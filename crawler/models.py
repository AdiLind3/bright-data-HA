# -*- coding: utf-8 -*-
"""Shared dataclasses consumed by R3/R4/R5 (PRD section 3).

This module is deliberately dependency-free: it imports nothing from other ``crawler``
modules, so it is a safe shared home that no other module can cycle against.
``ManifestRecord`` is the row later serialized into ``manifest.json``; ``OtherDescriptor``
is the tiny, immutable summary of an unclassifiable asset held in state for the LLM pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ManifestRecord:
    """One saved asset. Mutable because ``relabel_and_reextract`` may later update the
    type/path/metadata of an asset first parked in the ``other`` bucket."""

    url: str
    normalized_url: str
    type: str  # html | image | video | pdf | other
    path: str  # actual joined path on disk, e.g. "<out_dir>/images/example.com_logo.png"
    status: str  # saved | failed
    content_type: str  # raw Content-Type header value
    size_bytes: int
    metadata: dict[str, Any] = field(default_factory=dict)
    links: list[str] | None = None  # HTML only: raw hrefs for R4; NOT serialized

    def to_dict(self) -> dict:
        """Serializable view for ``manifest.json``. Omits ``links`` on purpose: the manifest
        carries only ``link_count`` (which lives inside ``metadata``), not the raw hrefs."""
        return {
            "url": self.url,
            "normalized_url": self.normalized_url,
            "type": self.type,
            "path": self.path,
            "status": self.status,
            "content_type": self.content_type,
            "size_bytes": self.size_bytes,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class OtherDescriptor:
    """Immutable summary of an ``other``-bucket asset. The bytes stay on disk; only this
    small descriptor is held in state and shipped to the batched LLM classifier."""

    url: str
    normalized_url: str
    filename: str
    content_type: str
    ext: str
    magic_signature: str | None  # filetype.guess(body).mime, or None
    leading_hex: str  # first <=256 bytes, hex
    size_bytes: int
    saved_path: str
