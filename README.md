# Web Crawler

A from-scratch async web crawler. Given a seed URL, it discovers links, walks the
site staying on the seed's exact domain, and downloads four content types (HTML,
images, videos, PDFs) into type-separated folders, recording one metadata field per
file in a `manifest.json`. Every fetch goes through one black-box HTTP endpoint
(`GET /fetch?url=` returning `{statusCode, headers, body}`) that we code against but
do not implement; a swap-in `mock_api.py` of the same wire shape backs tests and
local runs.

The graded core is failure handling: the endpoint deliberately returns 404/403/429/500,
and the same URL can return different codes across attempts. The crawler classifies
permanent vs. transient failures, never overwhelms the API, never fetches or saves a
URL twice, stays on-domain, and logs progress.

## Approach

_TODO (R6): describe the async frontier + worker pool, the retry/back-pressure state
machine, and the layered content classifier._

## Assumptions

- **Wire format:** the endpoint's `body` cannot travel as raw bytes inside a JSON
  envelope, so binary payloads are assumed **base64-encoded**. `client.py` (the live
  adapter) base64-decodes `body` into `bytes`; `mock_api.py` emits the same convention.
  If the live endpoint uses a different encoding, only `client.py` changes.
- **Same domain = exact host match** (no subdomain folding): `www.example.com` is a
  different site from `example.com`.

## Running

_TODO (R5): CLI usage (`seed`, `--max-depth`, `--workers`, `--out-dir`)._

## Testing

_TODO: `pip install -e .[dev]` then `python -m pytest`._

## What I'd add with more time

Deliberately out of scope for this pass (see `plans/PRD.md` for the YAGNI line):
resumability, Redis or any distributed queue, a second queue decoupling download from
processing, robots.txt and politeness delays beyond back-pressure, content-hash dedup,
a Docker container plus a server database (Postgres/Redis), token bucket / circuit
breaker / proxy rotation, and redirect (3xx) following.
