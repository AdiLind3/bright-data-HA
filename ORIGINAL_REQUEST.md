# Original User Request

## 2026-07-22T10:42:02Z

Build a comprehensive end-to-end black-box test suite and evaluation harness for the web crawler system. The test suite uses an independent reference crawler (Requests + BeautifulSoup or Scrapy) to crawl a local synthetic test fixture site, generate an authoritative ground-truth baseline, execute the crawler system strictly as an external black-box CLI process, and verify that the crawler's outputs match the ground truth.

Working directory: c:/Dev/bright-data-HA
Integrity mode: demo

## Requirements

### R1. Local Test Fixture & Reference Ground-Truth Oracle
Build a synthetic test fixture site served over a local HTTP server (`http.server` or `aiohttp`) containing a comprehensive set of crawling edge cases: interlinked HTML pages, image/video/PDF assets, off-domain links, duplicate links, Content-Type mismatch header lies, and HTTP error responses (404, 403, 429, 500). Implement a reference ground-truth generator using standard web scraping tools (`requests` + `beautifulsoup4` or `scrapy`) that crawls this fixture independently and produces an authoritative ground-truth JSON manifest.

### R2. Strict Black-Box System Execution
The test harness must execute the crawler system as a black box (e.g., via subprocess CLI execution `python -m crawler.cli --seed ...`), passing configuration flags without importing internal module implementation details or modifying crawler source code.

### R3. E2E Verification & Diff Engine (`test_eval.py`)
Implement an automated Pytest test suite (`tests/test_eval.py`) that runs the black-box crawler against the fixture site and compares its `manifest.json` and `output/` directory against the ground-truth oracle:
- **URL Discovery & Domain Boundary:** 100% match of discovered on-domain URLs; zero off-domain URLs fetched.
- **Deduplication:** Exactly one saved file per unique normalized URL despite duplicate links.
- **Content Classification:** 100% match on file routing to `output/{html,images,videos,pdfs}/`.
- **Metadata Verification:** Verified extraction of title, link count, image dimensions, video duration, and PDF page counts (or `null` degradation).
- **Error Resilience:** System completes execution clean without crashing when encountering 404, 403, 429, or 500 status codes.

## Acceptance Criteria

### Ground-Truth & Fixture Creation
- [ ] Synthetic test fixture site exists under `tests/fixtures/site/` with known HTML, images, videos, PDFs, off-domain links, duplicate links, and error status routes.
- [ ] Reference oracle script generates an independent `ground_truth.json` manifest.

### Black-Box E2E Verification
- [ ] `pytest tests/test_eval.py` executes cleanly without importing crawler internal modules.
- [ ] Discovered on-domain URL set strictly equals ground-truth URL set.
- [ ] Zero off-domain URLs present in crawler output or database.
- [ ] File count and classification in `output/{html,images,videos,pdfs}/` match ground truth.
- [ ] Crawler handles 404, 403, 429, 500 status codes without process crash or hanging.
