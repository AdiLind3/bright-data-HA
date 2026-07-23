# -*- coding: utf-8 -*-
"""One-off conversion: Claude Code session JSONL -> readable markdown transcripts.

Reads every *.jsonl session file for this project under the Claude Code data dir and
writes one markdown file per session under ai-transcripts/, ordered by session start
time. Not part of the crawler package -- a docs-generation utility, not graded logic.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent

# Claude Code names each project's session directory after its working-directory path with
# every path separator and the drive colon each replaced by "-" individually (not collapsed
# -- e.g. c:\Dev\bright-data-HA -> c--Dev-bright-data-HA, two dashes after the drive letter
# since ":" and "\" each become their own "-"). Derive it from REPO_ROOT instead of
# hardcoding it so the script still works if the repo is ever cloned to a different path.
_PROJECT_DIR_NAME = re.sub(r"[\\/:]", "-", str(REPO_ROOT))
SESSIONS_DIR = Path.home() / ".claude" / "projects" / _PROJECT_DIR_NAME
OUT_DIR = REPO_ROOT / "ai-transcripts"

MAX_TOOL_RESULT_CHARS = 800
MAX_TOOL_INPUT_CHARS = 400

# Defense in depth: session transcripts can capture secrets a user pasted into a
# terminal (e.g. `$env:GEMINI_API_KEY=AIza...`) even after the live conversation
# already caught and fixed the leak. Redact known API-key shapes before writing.
_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),  # Google API keys
    re.compile(r"sk-[A-Za-z0-9]{20,}"),  # OpenAI-style keys
]


def _redact_secrets(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("<api-token>", text)
    return text


def _text_from_content(content) -> str:
    """Flatten an Anthropic-style content field (str or list of blocks) to markdown."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""

    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            parts.append(block.get("text", ""))
        elif btype == "tool_use":
            name = block.get("name", "?")
            raw_input = json.dumps(block.get("input", {}), ensure_ascii=False)
            if len(raw_input) > MAX_TOOL_INPUT_CHARS:
                raw_input = raw_input[:MAX_TOOL_INPUT_CHARS] + " …(truncated)"
            parts.append(f"\n> **Tool call:** `{name}`\n> ```\n> {raw_input}\n> ```")
        elif btype == "tool_result":
            result_content = block.get("content", "")
            if isinstance(result_content, list):
                result_text = "".join(
                    b.get("text", "") for b in result_content if isinstance(b, dict)
                )
            else:
                result_text = str(result_content)
            if len(result_text) > MAX_TOOL_RESULT_CHARS:
                result_text = result_text[:MAX_TOOL_RESULT_CHARS] + " …(truncated)"
            parts.append(f"\n> **Tool result:**\n> ```\n> {result_text}\n> ```")
        elif btype == "thinking":
            continue  # internal reasoning, not part of the user-facing transcript
    return "\n".join(p for p in parts if p.strip())


def _is_noise(text: str) -> bool:
    """Skip system-injected wrapper messages that add no transcript value."""
    stripped = text.strip()
    return stripped.startswith("<system-reminder>") or not stripped


def convert_session(path: Path) -> tuple[str | None, list[str]]:
    """Return (first_timestamp, markdown_lines) for one session JSONL file."""
    lines: list[str] = []
    first_ts: str | None = None

    with path.open(encoding="utf-8") as f:
        for raw_line in f:
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError:
                continue

            rtype = record.get("type")
            if rtype not in ("user", "assistant"):
                continue
            if record.get("isMeta"):
                continue

            message = record.get("message", {})
            role = message.get("role", rtype)
            text = _text_from_content(message.get("content"))
            if _is_noise(text):
                continue

            ts = record.get("timestamp")
            if first_ts is None and ts:
                first_ts = ts

            heading = "### User" if role == "user" else "### Assistant"
            lines.append(f"{heading}\n\n{_redact_secrets(text)}\n")

    return first_ts, lines


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sessions = []
    for path in sorted(SESSIONS_DIR.glob("*.jsonl")):
        first_ts, md_lines = convert_session(path)
        if not md_lines:
            logger.info("skipping %s: no user/assistant content", path.name)
            continue
        sessions.append((first_ts or "0000", path.stem, md_lines))

    sessions.sort(key=lambda s: s[0])

    for idx, (first_ts, session_id, md_lines) in enumerate(sessions, start=1):
        date_part = first_ts.split("T")[0] if first_ts != "0000" else "unknown-date"
        out_name = f"{idx:02d}_{date_part}_{session_id[:8]}.md"
        out_path = OUT_DIR / out_name
        header = (
            f"# Claude Code session — {date_part}\n\n"
            f"Session id: `{session_id}` · {len(md_lines)} turns\n\n---\n\n"
        )
        out_path.write_text(header + "\n".join(md_lines), encoding="utf-8")
        logger.info("wrote %s (%d turns)", out_path, len(md_lines))

    logger.info("done: %d session transcripts written to %s", len(sessions), OUT_DIR)


if __name__ == "__main__":
    main()
