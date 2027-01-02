"""Tests for Docker healthcheck heartbeat and sidecar resilience fixes."""

import asyncio
import os
import sys
import types

import httpx
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import main
from services.chatbot import media, power_tools, urlreader, websearch


def test_health_file_touch_and_clear(tmp_path, monkeypatch):
    hf = tmp_path / "unmei-healthy"
    monkeypatch.setattr(main, "_HEALTH_FILE", str(hf))

    main._touch_health()
    assert hf.exists()
    assert int(hf.read_text(encoding="utf-8")) > 0

    main._clear_health()
    assert not hf.exists()
    # Idempotent when already missing
    main._clear_health()


def test_unmei_heartbeat_respects_ready_and_closed(tmp_path, monkeypatch):
    hf = tmp_path / "unmei-healthy"
    monkeypatch.setattr(main, "_HEALTH_FILE", str(hf))

    bot = main.Unmei()
    monkeypatch.setattr(bot, "is_ready", lambda: False)
    monkeypatch.setattr(bot, "is_closed", lambda: False)
    asyncio.run(bot._heartbeat.coro(bot))
    assert not hf.exists()

    monkeypatch.setattr(bot, "is_ready", lambda: True)
    monkeypatch.setattr(bot, "is_closed", lambda: True)
    asyncio.run(bot._heartbeat.coro(bot))
    assert not hf.exists()

    monkeypatch.setattr(bot, "is_closed", lambda: False)
    asyncio.run(bot._heartbeat.coro(bot))
    assert hf.exists()


def test_unmei_setup_hook_clears_stale_health_and_close_removes_it(tmp_path, monkeypatch):
    hf = tmp_path / "unmei-healthy"
    hf.write_text("123", encoding="utf-8")
    monkeypatch.setattr(main, "_HEALTH_FILE", str(hf))

    bot = main.Unmei()
    loaded = []
    started = []
    canceled = []

    monkeypatch.setattr(main.store, "init", lambda: None)
    monkeypatch.setattr(main.llm, "load_persisted_model", lambda: "test-model")
    monkeypatch.setattr(main.llm, "get_model", lambda: "test-model")

    async def fake_load_extension(ext):
        loaded.append(ext)

    monkeypatch.setattr(bot, "load_extension", fake_load_extension)
    monkeypatch.setattr(bot._heartbeat, "is_running", lambda: False)
    monkeypatch.setattr(bot._heartbeat, "start", lambda: started.append(True))

    asyncio.run(bot.setup_hook())
    assert not hf.exists()
    assert tuple(loaded) == main.COGS
    assert started == [True]

    # Simulate live heartbeat file, then shutdown via close()
    main._touch_health()
    assert hf.exists()

    async def fake_super_close(self):
        return None

    monkeypatch.setattr(main.commands.Bot, "close", fake_super_close)
    monkeypatch.setattr(bot._heartbeat, "is_running", lambda: True)
    monkeypatch.setattr(bot._heartbeat, "cancel", lambda: canceled.append(True))
    monkeypatch.setattr(main.llm, "close_client", lambda: None)
    monkeypatch.setattr(main.embeddings, "close_client", lambda: None)
    monkeypatch.setattr(main.media, "close_client", lambda: None)
    monkeypatch.setattr(main.store, "close", lambda: None)

    asyncio.run(bot.close())
    assert canceled == [True]
    assert not hf.exists()


def test_raw_search_hits_falls_back_across_backends_and_normalizes_href(monkeypatch):
    calls = []

    def _searx_fail(q, n=3):
        calls.append("searxng")
        raise RuntimeError("searxng restarting")

    def _browser_none(q, n=3):
        calls.append("browser")
        return None

    def _ddgs_ok(q, n=3):
        calls.append("ddgs")
        return [{"title": "Hit", "body": "Snippet", "href": "https://example.com/hit"}]

    monkeypatch.setattr(websearch, "_search_searxng", _searx_fail)
    monkeypatch.setattr(websearch, "_search_browser", _browser_none)
    monkeypatch.setattr(websearch, "_search_ddgs", _ddgs_ok)

    hits = power_tools._raw_search_hits("python", max_results=3)
    assert calls == ["searxng", "browser", "ddgs"]
    assert hits == [{"title": "Hit", "body": "Snippet", "href": "https://example.com/hit", "url": "https://example.com/hit"}]


def test_render_page_closes_context_and_browser_on_goto_error(monkeypatch):
    closed = []

    class Page:
        def goto(self, *a, **kw):
            raise TimeoutError("lightpanda slow")

    class Ctx:
        def new_page(self):
            return Page()

        def close(self):
            closed.append("ctx")

    class Browser:
        def new_context(self, **kw):
            return Ctx()

        def close(self):
            closed.append("browser")

    class PW:
        chromium = types.SimpleNamespace(connect_over_cdp=lambda *a, **k: Browser())

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    mod = types.ModuleType("playwright.sync_api")
    mod.sync_playwright = lambda: PW()
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", mod)
    monkeypatch.setattr(urlreader, "_BROWSER_ENABLED", True)
    monkeypatch.setattr(urlreader, "_validate_public_url", lambda u: True)

    assert urlreader._render_page("https://example.com") is None
    assert closed == ["ctx", "browser"]


def test_transcribe_audio_retries_once_on_transient_error(monkeypatch):
    monkeypatch.setattr(media, "_TRANSCRIBE_RETRY_DELAY_S", 0.0)
    attempts = []

    class FakeResp:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=self)

        def json(self):
            return self._payload

    # 1. HTTP 503 -> retry -> 200 OK
    def fake_post_503(*a, **kw):
        attempts.append("503_case")
        if len(attempts) == 1:
            return FakeResp(503, {})
        return FakeResp(200, {"text": "halo dunia"})

    monkeypatch.setattr(httpx, "post", fake_post_503)
    assert media.transcribe_audio(b"ogg") == "halo dunia"
    assert len(attempts) == 2

    # 2. ConnectError -> retry -> 200 OK
    attempts.clear()

    def fake_post_conn(*a, **kw):
        attempts.append("conn_case")
        if len(attempts) == 1:
            raise httpx.ConnectError("whisper restarting")
        return FakeResp(200, {"text": "berhasil"})

    monkeypatch.setattr(httpx, "post", fake_post_conn)
    assert media.transcribe_audio(b"ogg") == "berhasil"
    assert len(attempts) == 2

    # 3. Non-retryable 400 -> no retry
    attempts.clear()

    def fake_post_400(*a, **kw):
        attempts.append("400_case")
        return FakeResp(400, {})

    monkeypatch.setattr(httpx, "post", fake_post_400)
    assert media.transcribe_audio(b"ogg") is None
    assert len(attempts) == 1
