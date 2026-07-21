# 🕷️ Web Crawler — Take-Home Assignment v1.1

> **Level:** Junior to Mid-Level Engineer

## Overview

Your task is to build a **site crawler** from scratch.

The crawler starts from a given seed URL (a website's main page) and
systematically discovers and downloads content across the entire site —
HTML pages, images, videos, and PDFs.

We want to see clean, working, well-organized code. You may use any tools
you like, including AI coding assistants. **You are fully accountable for
every line of code you submit** — be ready to explain any part of it.

---

## The Fetch API

Your crawler retrieves all web content through a single external HTTP
service. **You do not implement this service** — treat it as a given,
black-box dependency that already exists. Write your crawler as if this
endpoint is live.

### Endpoint

```
GET http://mock-api.mock.com/fetch?url=<encoded_url>
```

You pass it any URL you want to fetch; it returns that URL's content.

### Response

```typescript
interface FetchResponse {
  statusCode: number;
  headers:    Record<string, string>;   // Content-Type, Content-Length,
                                         // Location, Retry-After, ETag, ...
  body:       Buffer | null;
}

async function fetchUrl(url: string): Promise<FetchResponse>;
```

for example:

```jsonc
{
  "statusCode": 200,
  "headers": {
    "Content-Type":   "text/html",   // what you actually received
    "Content-Length": "10342",
  },
  "body": "<content>"
}
```

The response `headers` carry useful information — for example, the
`Content-Type` tells you what kind of content you actually received.
Don't assume a URL's extension always tells you the truth.

### Status Codes

We've kept the set of status codes small. Each represents a distinct
situation your crawler will realistically encounter, and each should be
handled appropriately:

| statusCode | Meaning                    | What it implies for you                            |
|------------|----------------------------|----------------------------------------------------|
| `200`      | **Success**                | Body contains the requested content.               |
| `404`      | **Not Found**              | The URL does not exist. Don't bother retrying it.  |
| `429`      | **Rate Limited**           | You're going too fast. Slow down. (Check headers — the API may tell you how long to wait.) |
| `403`      | **Blocked**                | This request was blocked. Retrying it as-is won't help. |
| `500`      | **Temporary Server Error** | Something failed on the other side. It might work if you try again later. |

> The same URL may return different status codes on different attempts.
> Think about which failures are permanent and which are worth retrying.

---

## Requirements

### Core Behavior

- Accept a **seed URL** as input (e.g., `https://example.com`)
- Crawl the site starting from that URL, following links it discovers
- Stay within the **same domain** as the seed URL
- Never visit the same URL twice
- **Deduplicate** — never save the same URL's content more than once
- Download and save four types of content:
  - HTML pages
  - Images (`.jpg`, `.png`, `.gif`, `.webp`, `.svg`, etc.)
  - Videos (`.mp4`, `.webm`, `.ogg`, etc.)
  - PDF documents (`.pdf`)

### Output

Save downloaded content into **separate directories by type**:

```
output/
├── html/
├── images/
├── videos/
└── pdfs/
```

Choose a filenaming approach that avoids collisions (two different pages
might both link to `logo.png`) and keeps results traceable to their source.

### Per-Type Processing

Downloading isn't quite enough. For each file type, do one small processing
step and record the result somewhere sensible (e.g., a `manifest.json`):

| Type       | Task                                                          |
|------------|---------------------------------------------------------------|
| **HTML**   | Record the page `<title>` and the number of links found.      |
| **Images** | Record the image dimensions (width × height) and file size.   |
| **Videos** | Record the file size and, if available, the duration.         |
| **PDFs**   | Record the number of pages and the title, if present.         |

Keep it simple — pick a good library for each. We just want to see you can
work with each content type.

### Resilience

- Transient failures should not crash the whole crawler
- Don't overwhelm the API — be considerate about how fast you send requests
- Provide meaningful **logging or progress output** so we can see what's happening

---

## Persistence (Recommended)

We recommend using a **database** to keep track of what your crawler is
doing — which URLs have been visited, which are pending, which failed and
why, and any metadata worth keeping.

You're free to choose the database. A simple, well-used one is better than
a complex one used poorly. If you'd like to use an external service (like
Redis or a message queue) you may, but it is **not required** — only add it
if it genuinely helps.

---

## Deliverables

1. **Your complete solution**, pushed to the private repository we created
   for you. Your commit history is part of the submission.

2. **A short README** explaining:
   - What approach you took and why
   - Any assumptions you made
   - What you'd add or improve with more time

3. **An AI work log** (`AI_WORKLOG.md` in the repo root) stating:
   - Which **IDE / platform / coding agent** you used to perform the task
     (e.g., Cursor, Claude Code, VS Code + Copilot, Windsurf, plain editor)
   - Which **model(s)** you used at each step of the work
     (e.g., "planning with Claude Opus, implementation with GPT-5,
     debugging with Gemini")
   - If you worked **without** AI assistance, simply state that.

4. **The full transcript(s) of your conversation(s)** with the coding
   agent/assistant, committed to the repository (e.g., under `ai-transcripts/`).
   Export in whatever format your tool supports — markdown, JSON, or plain
   text are all fine. If your tool cannot export a session, screenshots or
   a copy-paste of the conversation are acceptable.

> We allow and encourage AI use — this is not a trap. We want to see how
> you direct, verify, and take ownership of AI-assisted work. The transcript
> is evaluated as part of your engineering process, exactly like your commits.

---

## What We're Looking For

We read every line of code. We care about:

- **Does it work correctly?**
- **Is the code clean and easy to follow?**
- **How does it behave when things go wrong?**
- **Is the structure sensible?**

You don't need to build everything perfectly. We'd rather see a focused,
solid solution than an over-engineered one with rough edges.

---

## Submission

Submit a link to a **Git repository** with your complete solution.
Your commit history is part of the submission.

> Good luck — build something you'd be happy to walk us through in a code review.
