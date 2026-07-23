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

The crawler is four layers, each with a single responsibility (`crawler/` module = layer):

- **Frontier + worker pool** (`crawler.py`) - one `asyncio.Queue` of `(normalized_url, depth)`
  pairs, drained by a bounded pool of worker coroutines (`--workers`, default 5). Dedup is a
  single check-and-add against `state.visited` with no `await` between the membership test and
  the add, so concurrent workers can never enqueue the same URL twice. The run terminates via
  `queue.join()` + cancelling the now-idle workers - no polling, no manual "is anything left"
  bookkeeping.
- **Retry / back-pressure state machine** (`fetcher.py` + `state.py`) - `fetch_with_retry` is the
  one place that turns a status code into a decision: `404`/`403` are permanent (recorded as
  failed, never retried); `500` and transport errors retry with jittered exponential backoff up
  to a bound; `429` triggers a *global* pause shared by every worker (`state.pause_until`),
  honoring the `Retry-After` header when the API supplies one, so one worker's rate limit slows
  the whole crawl down rather than only itself.
- **Layered content classifier** (`content.py` + `processors.py`) - `classify` maps fetched bytes
  to a type through a strict chain: an unmistakable HTML-body sniff first (catches a real HTML
  page served with a lying binary `Content-Type`), then the `Content-Type` header, then the URL
  extension, then a magic-byte sniff (`filetype`), falling back to `other`. `processors.process`
  then does the one required per-type extraction: HTML title + link count (`BeautifulSoup`),
  image dimensions + size (`Pillow`), video duration + size (`pymediainfo`; `None` on files it
  can't read, e.g. a header-only stub with no track data - honest about the tool's limits rather
  than hand-parsing MP4 boxes), PDF page count + title (`pypdf`).
- **Persistence** (`store.py`) - a SQLite write-through mirror (`urls` + `metadata` tables, plus a
  `records` view) updated as the crawl progresses, so the run's state survives a crash and is
  queryable mid-crawl; `manifest.py` derives the final `manifest.json` from the in-memory records
  once the crawl finishes.

Beyond the four required layers, an optional fifth pass, `--llm-fallback` (`llm_fallback.py`,
batched Gemini calls via `google-genai`), re-examines whatever lands in the `other` bucket at
the end of a crawl. This is not required by the assignment - the layered classifier above already
covers "don't trust the extension" - and is a deliberate extra to show working with an LLM API
from the crawler side, not a substitute for the graded classification chain. It is fully optional
(off by default, degrades to a no-op on any failure) and does not affect grading if ignored.

`cli.py` wires these together behind `python -m crawler.cli`, opening one shared
`httpx.AsyncClient` for the whole crawl (not one per fetch, which would exhaust sockets on a
real site) and treating only unexpected fatal errors (e.g. the store failing to open) as a
process-level failure - a single bad URL is logged and skipped, never crashes the run.

## Assumptions

- **Wire format:** the endpoint's `body` cannot travel as raw bytes inside a JSON
  envelope, so binary payloads are assumed **base64-encoded**. `client.py` (the live
  adapter) base64-decodes `body` into `bytes`; `mock_api.py` emits the same convention.
  If the live endpoint uses a different encoding, only `client.py` changes.
- **Same domain = exact host match** (no subdomain folding): `www.example.com` is a
  different site from `example.com`.

## Running

```
python -m crawler.cli --seed <url> [options]
```

| Flag | Default | Meaning |
|---|---|---|
| `--seed` | required | Seed URL to start the crawl from. |
| `--out-dir` | `./output` | Output directory (see layout below). |
| `--max-depth` | `3` | Maximum crawl depth (the seed page is depth 0). |
| `--workers` | `5` | Number of concurrent worker coroutines. |
| `--llm-fallback` | off | Enable the Gemini classifier for the `other` bucket. Needs `GEMINI_API_KEY` or `GOOGLE_API_KEY` - read from a `.env` file in the working directory (via `python-dotenv`) if not already exported in the shell. |
| `--db-path` | `<out-dir>/crawler.db` | SQLite audit-trail DB path. |
| `--max-content-bytes` | 50 MB | Skip metadata parsing (not saving) for bodies larger than this. |
| `--log-level` | `INFO` | Logging level. |

Output layout under `--out-dir`:

```
<out-dir>/crawler.db            SQLite audit mirror
<out-dir>/manifest.json         derived manifest
<out-dir>/output/{html,images,videos,pdfs,other}/   saved assets
```

Example:

```
python -m crawler.cli --seed https://example.com --max-depth 3 --workers 5 --out-dir ./output
```

## Testing

```
pip install -e .[dev]
python -m pytest
```

`.[dev]` installs `pytest` + `pytest-asyncio` on top of the core dependencies; the optional
`google-genai` fallback (`.[llm]`) is not required to run the suite - `llm_fallback.py`'s tests
mock the client.

## What I'd add with more time

Deliberately out of scope for this pass (see `plans/PRD.md` for the YAGNI line):
resumability, Redis or any distributed queue, a second queue decoupling download from
processing, robots.txt and politeness delays beyond back-pressure, content-hash dedup,
a Docker container plus a server database (Postgres/Redis), token bucket / circuit
breaker / proxy rotation, and redirect (3xx) following.

One smaller item consciously left alone: `--llm-fallback` has full unit coverage but no true
end-to-end smoke test driving a real crawl with the flag on; the unit tests already cover the
risky edges (missing key, missing package, a raising client constructor), so this was judged
sufficient for now rather than added for its own sake.

(`client.py`'s original JSON-gateway adapter, `fetch_url`, was removed - it was superseded by
`fetch_direct` for the live CLI path early on and had gone fully unused, duplicating
`fetch_direct`'s transport-error translation for no code path that ships.)
