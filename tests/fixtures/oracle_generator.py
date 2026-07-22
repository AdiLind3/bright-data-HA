# -*- coding: utf-8 -*-
"""Reference Ground-Truth Oracle Generator.

Independent reference web crawler and metadata extractor using `httpx` and `beautifulsoup4`.
Crawls a target website starting from a seed URL, enforces domain boundary rules,
collects off-domain links, handles HTTP error routes, classifies content, extracts metadata,
and generates `ground_truth.json`.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
from pathlib import Path
from typing import Any
import urllib.parse

from bs4 import BeautifulSoup
import filetype
import httpx
from PIL import Image
import pypdf

from crawler.urls import normalize, same_domain

logger = logging.getLogger(__name__)


def classify_content(content_type: str, url: str, body: bytes) -> str:
    """Classify response content into html, image, video, pdf, or other."""
    # 1. Magic-byte inspection via filetype
    kind = filetype.guess(body)
    if kind is not None:
        mime = kind.mime.lower()
        if mime == "application/pdf":
            return "pdf"
        if mime.startswith("image/"):
            return "image"
        if mime.startswith("video/"):
            return "video"
        if mime in ("text/html", "application/xhtml+xml"):
            return "html"

    # 2. PDF magic bytes check fallback
    if body.startswith(b"%PDF"):
        return "pdf"

    # 3. HTML content inspection (handles header lies such as header_lie.jpg)
    stripped_body = body.lstrip()
    lower_head = stripped_body[:512].lower()
    if (
        lower_head.startswith(b"<!doctype html")
        or lower_head.startswith(b"<html")
        or b"<html" in lower_head
    ):
        return "html"

    # 4. Content-Type header fallback
    ct_clean = content_type.lower().split(";")[0].strip()
    if ct_clean in ("text/html", "application/xhtml+xml"):
        return "html"
    if ct_clean.startswith("image/"):
        return "image"
    if ct_clean.startswith("video/"):
        return "video"
    if ct_clean == "application/pdf":
        return "pdf"

    # 5. URL extension fallback
    parsed = urllib.parse.urlsplit(url)
    ext = Path(parsed.path).suffix.lower()
    if ext in (".html", ".htm"):
        return "html"
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        return "image"
    if ext in (".mp4", ".webm", ".avi", ".mov"):
        return "video"
    if ext == ".pdf":
        return "pdf"

    return "other"


def extract_video_duration(body: bytes) -> float | None:
    """Extract video duration in seconds using pymediainfo or MP4 header parsing, or None."""
    try:
        import pymediainfo
        import tempfile
        import os

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            tmp.write(body)
            tmp_path = tmp.name

        try:
            media_info = pymediainfo.MediaInfo.parse(tmp_path)
            for track in media_info.tracks:
                if track.track_type in ("General", "Video"):
                    if track.duration:
                        return float(track.duration) / 1000.0
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
    except Exception:
        pass

    # Direct MP4 mvhd box parsing fallback
    try:
        idx = body.find(b"mvhd")
        if idx != -1:
            payload_start = idx + 4
            version = body[payload_start]
            if version == 0:
                timescale = int.from_bytes(body[payload_start + 12 : payload_start + 16], "big")
                duration = int.from_bytes(body[payload_start + 16 : payload_start + 20], "big")
                if timescale > 0:
                    return float(duration) / float(timescale)
    except Exception:
        pass

    return None


def extract_metadata(file_type: str, body: bytes) -> dict[str, Any]:
    """Extract type-specific metadata."""
    if file_type == "html":
        try:
            soup = BeautifulSoup(body, "html.parser")
            title = ""
            if soup.title and soup.title.string:
                title = soup.title.string.strip()
            links = soup.find_all("a", href=True)
            return {"title": title, "link_count": len(links)}
        except Exception:
            return {"title": "", "link_count": 0}

    if file_type == "image":
        try:
            with Image.open(io.BytesIO(body)) as img:
                w, h = img.size
                return {"width": w, "height": h}
        except Exception:
            return {"width": 0, "height": 0}

    if file_type == "video":
        duration = extract_video_duration(body)
        return {"duration": duration}

    if file_type == "pdf":
        try:
            reader = pypdf.PdfReader(io.BytesIO(body))
            page_count = len(reader.pages)
            title = reader.metadata.title if (reader.metadata and reader.metadata.title) else None
            return {"page_count": page_count, "title": title}
        except Exception:
            return {"page_count": 0, "title": None}

    return {}


def generate_ground_truth(seed_url: str, output_json_path: Path) -> dict[str, Any]:
    """Crawl seed_url, build oracle reference dataset, and write ground_truth.json."""
    seed_norm = normalize(seed_url)

    queue: list[str] = [seed_norm]
    visited_set: set[str] = set()
    queued_set: set[str] = {seed_norm}
    on_domain_urls: list[str] = []
    off_domain_urls_set: set[str] = set()
    error_routes: dict[str, int] = {}
    records: list[dict[str, Any]] = []

    client = httpx.Client(timeout=10.0, follow_redirects=True)
    try:
        while queue:
            current_url = queue.pop(0)
            if current_url in visited_set:
                continue

            visited_set.add(current_url)

            try:
                response = client.get(current_url)
            except Exception as exc:
                logger.warning("Failed to fetch %s: %s", current_url, exc)
                error_routes[current_url] = 0
                continue

            if response.status_code != 200:
                error_routes[current_url] = response.status_code
                continue

            # on_domain_urls is the SAVED set (200 only): appended after the status check so it
            # equals the set of records the crawler is expected to persist. Failed routes live in
            # error_routes; saved + failed == visited still holds.
            on_domain_urls.append(current_url)

            content_type = response.headers.get("content-type", "")
            body = response.content
            file_type = classify_content(content_type, current_url, body)
            metadata = extract_metadata(file_type, body)

            # Discover links if HTML
            if file_type == "html":
                try:
                    soup = BeautifulSoup(body, "html.parser")
                    for a_tag in soup.find_all("a", href=True):
                        raw_href = a_tag["href"].strip()
                        if not raw_href or raw_href.startswith(("javascript:", "mailto:", "tel:")):
                            continue

                        norm_link = normalize(raw_href, base=current_url)
                        if same_domain(norm_link, seed_norm):
                            if norm_link not in queued_set and norm_link not in visited_set:
                                queued_set.add(norm_link)
                                queue.append(norm_link)
                        else:
                            off_domain_urls_set.add(norm_link)
                except Exception as exc:
                    logger.warning("Error extracting links from %s: %s", current_url, exc)

            record = {
                "normalized_url": current_url,
                "type": file_type,
                "status": "saved",
                "content_type": content_type,
                "size_bytes": len(body),
                "metadata": metadata,
            }
            records.append(record)
    finally:
        client.close()

    by_type = {"html": 0, "image": 0, "video": 0, "pdf": 0, "other": 0}
    for rec in records:
        t = rec["type"]
        if t in by_type:
            by_type[t] += 1
        else:
            by_type["other"] += 1

    ground_truth = {
        "seed": seed_url,
        "on_domain_urls": on_domain_urls,
        "off_domain_urls_encountered": sorted(list(off_domain_urls_set)),
        "error_routes": error_routes,
        "expected_counts": {
            "visited": len(visited_set),
            "saved": len(records),
            "failed": len(error_routes),
            "by_type": by_type,
        },
        "records": records,
    }

    output_json_path = Path(output_json_path)
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_json_path, "w", encoding="utf-8") as f:
        json.dump(ground_truth, f, indent=2, ensure_ascii=False)

    return ground_truth


def main() -> None:
    parser = argparse.ArgumentParser(description="Reference Ground-Truth Oracle Generator")
    parser.add_argument("--seed", required=True, help="Seed URL to crawl")
    parser.add_argument("--out", required=True, help="Output JSON path for ground_truth.json")
    args = parser.parse_args()

    out_path = Path(args.out)
    generate_ground_truth(args.seed, out_path)
    print(f"Ground truth successfully written to {out_path}")


if __name__ == "__main__":
    main()
