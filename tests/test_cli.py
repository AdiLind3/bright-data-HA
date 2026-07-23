# -*- coding: utf-8 -*-
"""Tests for crawler.cli -- the CLI entry point wiring (R4c).

Written test-first (CLAUDE.md sections 2/3) to pin a Gemini code-review finding: cli.py
must open ONE shared ``httpx.AsyncClient`` for the whole crawl and bind it into the fetch
callable it hands to ``crawler.run``, instead of letting every fetch open (and close) its
own client -- a real crawl of many URLs would otherwise exhaust sockets / lose pooling.

These are hermetic unit tests: no real network IO. ``httpx.AsyncClient.get`` is patched to
a canned coroutine so nothing ever leaves the process, and ``crawler.cli.run`` (the
orchestrator entry point ``cli._run`` calls) is replaced with a stub that drives the
injected ``fetch`` callable several times, simulating a multi-URL crawl.
"""

import argparse

import google.genai as genai
import httpx
import pytest

import crawler.cli as cli_mod
from crawler.store import Store


async def test_cli_run_reuses_one_http_client_across_multiple_fetches(tmp_path, monkeypatch):
    """Finding 1 regression test.

    Seam chosen: ``httpx.AsyncClient.__init__`` is patched globally (via monkeypatch, so it
    is undone automatically) to count constructions. That is the most direct place to
    observe "one shared session for the whole crawl" vs. "one session per fetch" without
    spinning up real network IO or a local server -- the actual reusable seam
    (``crawler.client._client``) only calls ``httpx.AsyncClient()`` when no session is
    injected, so counting constructor calls is equivalent to counting how many independent
    clients were opened.

    ``crawler.cli.run`` is replaced with a stub that ignores the seed graph and instead
    calls the ``fetch`` callable it was given 3 times, simulating a crawl that fetches
    several URLs. Today, ``cli._run`` forwards ``crawler.client.fetch_direct`` directly
    (its ``session`` defaults to ``None``), so each of those 3 ``fetch`` calls opens (and
    closes) its OWN ``AsyncClient`` -- the constructor fires 3 times, not once. The fix
    requires ``cli._run`` to open a single ``AsyncClient`` for the whole run (e.g. via
    ``functools.partial(fetch_direct, session=client)``) so this count collapses to 1.
    """
    constructed = []
    real_init = httpx.AsyncClient.__init__

    def spy_init(self, *args, **kwargs):
        constructed.append(1)
        return real_init(self, *args, **kwargs)

    async def fake_get(self, *args, **kwargs):
        # Never touch the network; any AsyncClient.get (real or the CLI's shared one)
        # is answered locally.
        return httpx.Response(200, content=b"ok")

    monkeypatch.setattr(httpx.AsyncClient, "__init__", spy_init)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    fetch_calls = []

    async def fake_crawler_run(seed, fetch, *, out_dir, store=None, **kwargs):
        # Simulate a crawl that fetches several URLs through the callable cli._run built.
        for i in range(3):
            await fetch(f"http://example.test/{i}")
            fetch_calls.append(i)
        return []

    monkeypatch.setattr(cli_mod, "run", fake_crawler_run)

    args = argparse.Namespace(
        seed="http://example.test/",
        workers=5,
        max_depth=3,
        max_content_bytes=50 * 1024 * 1024,
    )
    out_dir = tmp_path
    content_dir = out_dir / "output"
    store = Store(out_dir / "crawler.db")
    try:
        await cli_mod._run(args, store, content_dir, out_dir, llm_client=None)
    finally:
        store.close()

    assert len(fetch_calls) == 3, "the stub crawl must have driven 3 simulated fetch calls"
    assert len(constructed) <= 1, (
        "expected httpx.AsyncClient constructed at most once for the whole crawl "
        f"(one shared session), but it was constructed {len(constructed)} times"
    )


def test_build_llm_client_degrades_to_none_when_genai_client_construction_raises(monkeypatch):
    """Regression test: a broken google-genai client must degrade to None, not crash the crawl.

    ``_build_llm_client`` documents (its own docstring) that it "never raises" and that a
    broken client degrades to ``None`` (A15). Today ``genai.Client(api_key=api_key)`` on line
    91 sits OUTSIDE any try/except, so a malformed key, a transient client-setup error, or any
    other exception raised while constructing the client propagates straight out of
    ``_build_llm_client``. Since ``main`` calls ``_build_llm_client`` inside its own outer
    ``try/except Exception: return 1`` block, that turns a should-be-harmless LLM-client
    hiccup into a fatal crawl failure (exit code 1) instead of the documented "fallback
    disabled, crawl proceeds" behavior.

    Seam chosen: monkeypatch ``google.genai.Client`` (the exact attribute ``_build_llm_client``
    calls after its lazy ``import google.genai as genai``) to a constructor that raises
    ``ValueError``, simulating a broken client, and call ``_build_llm_client`` directly -- the
    most direct unit-level place to prove the contract without touching real network IO.
    """
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    def broken_client_ctor(*args, **kwargs):
        raise ValueError("bad key")

    monkeypatch.setattr(genai, "Client", broken_client_ctor)

    result = cli_mod._build_llm_client(enabled=True)

    assert result is None, (
        "a genai.Client() construction failure must degrade to None (fallback disabled) "
        "per _build_llm_client's own documented contract (A15), not raise/propagate"
    )


def test_main_returns_zero_even_when_genai_client_construction_raises(tmp_path, monkeypatch):
    """Higher-level companion: a broken LLM client must not turn the whole crawl into exit 1.

    Drives ``crawler.cli.main`` end-to-end with ``--llm-fallback`` and a present API key, but
    with ``google.genai.Client`` patched to raise. ``crawler.cli.run`` (the orchestrator) is
    stubbed to a trivial no-op crawl so this stays hermetic -- the point under test is purely
    whether the LLM-client construction failure escapes ``_build_llm_client`` and trips
    ``main``'s outer fatal-error handler, not the crawl logic itself.
    """
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    def broken_client_ctor(*args, **kwargs):
        raise ValueError("bad key")

    monkeypatch.setattr(genai, "Client", broken_client_ctor)

    async def fake_crawler_run(seed, fetch, *, out_dir, store=None, **kwargs):
        return []

    monkeypatch.setattr(cli_mod, "run", fake_crawler_run)

    exit_code = cli_mod.main(
        [
            "--seed",
            "http://example.test/",
            "--out-dir",
            str(tmp_path),
            "--llm-fallback",
        ]
    )

    assert exit_code == 0, (
        "main() must return 0 (success) even though genai.Client() raised during LLM-client "
        "construction -- the fallback should degrade to None and the crawl should proceed"
    )


def test_main_loads_gemini_api_key_from_dotenv_file(tmp_path, monkeypatch, caplog):
    """Regression test: a ``.env`` file in the CWD must populate GEMINI_API_KEY before
    ``_build_llm_client`` reads ``os.environ`` (bug: nothing in the codebase ever calls
    ``load_dotenv()``, so a real ``.env`` with a real key is silently ignored and the crawl
    always logs "no GEMINI_API_KEY/GOOGLE_API_KEY found" and disables the fallback).

    Neither key is set directly in the process environment -- only written to a ``.env``
    file in a temp CWD that ``main()`` is invoked from. The fix under test is expected to
    call ``load_dotenv()`` (or equivalent) early in ``main()``, before
    ``_build_llm_client(args.llm_fallback)`` runs, so python-dotenv's own upward search
    finds this ``.env`` and loads it into ``os.environ``.

    ``google.genai.Client`` is patched to a fake constructor (mirroring the existing
    broken-client tests' seam) that records the ``api_key`` it was called with instead of
    making a real network call, so we can assert the client was built with the key that
    came from the ``.env`` file specifically -- not a coincidentally-preset env var.
    """
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=test-key-from-dotenv\n", encoding="utf-8")

    seen_api_keys = []

    class FakeClient:
        def __init__(self, api_key=None, **kwargs):
            seen_api_keys.append(api_key)

    monkeypatch.setattr(genai, "Client", FakeClient)

    async def fake_crawler_run(seed, fetch, *, out_dir, store=None, **kwargs):
        return []

    monkeypatch.setattr(cli_mod, "run", fake_crawler_run)

    out_dir = tmp_path / "out"
    with caplog.at_level("WARNING"):
        exit_code = cli_mod.main(
            [
                "--seed",
                "http://example.test/",
                "--out-dir",
                str(out_dir),
                "--llm-fallback",
            ]
        )

    assert exit_code == 0
    assert seen_api_keys == ["test-key-from-dotenv"], (
        "expected google.genai.Client to be constructed with the GEMINI_API_KEY loaded from "
        f".env, but genai.Client was called with api_key values {seen_api_keys!r} -- the .env "
        "file was never loaded into os.environ before _build_llm_client ran"
    )
    assert "no GEMINI_API_KEY/GOOGLE_API_KEY found" not in caplog.text, (
        "the .env key should have satisfied _build_llm_client; it must not fall back to the "
        "missing-key warning"
    )
