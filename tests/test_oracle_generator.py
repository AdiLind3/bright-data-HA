# -*- coding: utf-8 -*-
"""Unit tests for Reference Ground-Truth Oracle Generator."""

import json
from pathlib import Path
import subprocess
import sys

from tests.fixtures.oracle_generator import generate_ground_truth
from tests.fixtures.server import run_fixture_server


def test_oracle_generator_crawl_and_validation(tmp_path: Path):
    """Test full crawl of local fixture server and ground truth validation."""
    gt_file = tmp_path / "ground_truth.json"

    with run_fixture_server() as server_url:
        gt_data = generate_ground_truth(server_url, gt_file)

        # 1. File exists and valid JSON
        assert gt_file.exists()
        with open(gt_file, "r", encoding="utf-8") as f:
            file_data = json.load(f)
        assert file_data == gt_data

        # 2. Seed URL recorded
        assert gt_data["seed"] == server_url

        # 3. Domain Boundary: On-domain vs Off-domain URLs
        on_domain_urls = gt_data["on_domain_urls"]
        off_domain_urls = gt_data["off_domain_urls_encountered"]

        # Check off-domain URL captured
        assert "http://external-domain.com/outside.html" in off_domain_urls
        # Verify 0 off-domain URLs visited or saved
        for record in gt_data["records"]:
            assert "external-domain.com" not in record["normalized_url"]

        # 4. Handle HTTP error status codes (404, 403, 429, 500)
        error_routes = gt_data["error_routes"]
        assert len(error_routes) == 4
        err_codes = set(error_routes.values())
        assert err_codes == {404, 403, 429, 500}

        # 5. Expected counts check
        counts = gt_data["expected_counts"]
        # on_domain_urls is the saved (200-only) set, so it matches the saved count, not visited.
        assert counts["saved"] == len(on_domain_urls)
        assert counts["saved"] == len(gt_data["records"])
        assert counts["failed"] == 4
        assert counts["saved"] + counts["failed"] == counts["visited"]

        # 6. Check specific record classification and metadata
        records_by_url = {r["normalized_url"]: r for r in gt_data["records"]}

        # Index page
        index_record = records_by_url[server_url]
        assert index_record["type"] == "html"
        assert index_record["metadata"]["title"] == "Synthetic Test Site Index"
        assert index_record["metadata"]["link_count"] == 15

        # Logo PNG
        logo_url = f"{server_url}assets/logo.png"
        assert logo_url in records_by_url
        logo_record = records_by_url[logo_url]
        assert logo_record["type"] == "image"
        assert logo_record["metadata"]["width"] == 10
        assert logo_record["metadata"]["height"] == 10

        # Intro MP4
        video_url = f"{server_url}assets/intro.mp4"
        assert video_url in records_by_url
        video_record = records_by_url[video_url]
        assert video_record["type"] == "video"
        assert video_record["metadata"]["duration"] == 5.0

        # Doc PDF
        pdf_url = f"{server_url}assets/doc.pdf"
        assert pdf_url in records_by_url
        pdf_record = records_by_url[pdf_url]
        assert pdf_record["type"] == "pdf"
        assert pdf_record["metadata"]["page_count"] == 1
        assert pdf_record["metadata"]["title"] == "Synthetic Test Document"

        # Header Lie Asset (served with Content-Type image/jpeg, but body is HTML)
        lie_url = f"{server_url}assets/header_lie.jpg"
        assert lie_url in records_by_url
        lie_record = records_by_url[lie_url]
        assert lie_record["type"] == "html"
        assert lie_record["metadata"]["title"] == "Header Lie Page"


def test_oracle_generator_cli_entry_point(tmp_path: Path):
    """Test CLI execution via python -m tests.fixtures.oracle_generator --seed <URL> --out <JSON_PATH>."""
    gt_file = tmp_path / "cli_ground_truth.json"

    with run_fixture_server() as server_url:
        cmd = [
            sys.executable,
            "-m",
            "tests.fixtures.oracle_generator",
            "--seed",
            server_url,
            "--out",
            str(gt_file),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0
        assert gt_file.exists()

        with open(gt_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        assert data["seed"] == server_url
        assert len(data["records"]) > 0
