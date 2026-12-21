"""Unit tests for the Unmei v2 performance, memory, and multimodal updates."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

from cogs import chat
from memory import store
from services.chatbot import brain, chatbot, llm, tools


def test_parallel_tool_execution_preserves_order(monkeypatch):
    """Multiple tool calls in one round run concurrently and keep original order."""
    calls_made = []
    barrier = threading.Barrier(2, timeout=2.0)

    def fake_execute(name, raw_args, **kw):
        args = json.loads(raw_args)
        calls_made.append(args["n"])
        # If sequential, barrier.wait() would time out — proves concurrency!
        barrier.wait()
        return f"res-{args['n']}"

    monkeypatch.setattr(tools, "_execute_tool", fake_execute)

    seen_convos = []
    round_num = {"i": 0}

    def fake_chat_message(convo, **kw):
        seen_convos.append(list(convo))
        if round_num["i"] == 0:
            round_num["i"] += 1
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c1", "function": {"name": "calculate", "arguments": json.dumps({"n": 1})}},
                    {"id": "c2", "function": {"name": "calculate", "arguments": json.dumps({"n": 2})}},
                ],
            }
        return {"role": "assistant", "content": "done"}

    monkeypatch.setattr(llm, "chat_message", fake_chat_message)

    reply = tools._generate_with_tools([{"role": "user", "content": "hi"}])
    assert reply == "done"
    tool_msgs = [m for m in seen_convos[-1] if m["role"] == "tool"]
    assert [(m["tool_call_id"], m["content"]) for m in tool_msgs] == [
        ("c1", "res-1"),
        ("c2", "res-2"),
    ]


def test_generate_with_tools_uses_stream_when_on_delta(monkeypatch):
    deltas = []

    def fake_stream(convo, **kw):
        if kw.get("on_delta"):
            kw["on_delta"]("Halo ")
            kw["on_delta"]("Halo dunia")
        return {"role": "assistant", "content": "Halo dunia"}

    monkeypatch.setattr(llm, "STREAM_ENABLED", True)
    monkeypatch.setattr(llm, "chat_stream", fake_stream)

    reply = tools._generate_with_tools(
        [{"role": "user", "content": "hi"}],
        on_delta=lambda t: deltas.append(t),
    )
    assert reply == "Halo dunia"
    assert deltas == ["Halo ", "Halo dunia"]


def test_extract_facts_includes_context_predicates_and_fast_model(tmp_path, monkeypatch):
    store.init(str(tmp_path / "mem.db"))
    try:
        store.store_message("ch1", "user", "kamu tinggal di mana?", guild_id="g1", user_id="u2", author="Budi")
        store.store_message("ch1", "user", "aku sekarang di Bandung", guild_id="g1", user_id="u1", author="Ichi")
        store.add_fact("user:u1", "tinggal di", "Jakarta", guild_id="g1")

        captured = {}

        def fake_chat(messages, **kw):
            captured["messages"] = messages
            captured["model"] = kw.get("model")
            return '[{"predicate": "tinggal di", "object": "Bandung"}]'

        monkeypatch.setattr(llm, "FAST_MODEL", "fast-test-model")
        monkeypatch.setattr(llm, "chat", fake_chat)

        n = brain.extract_facts("u1", "g1", "aku sekarang di Bandung", channel_id="ch1")
        assert n == 1
        assert captured["model"] == "fast-test-model"
        user_msg = captured["messages"][1]["content"]
        assert "kamu tinggal di mana?" in user_msg
        assert "tinggal di" in user_msg
        facts = store.facts_for("user:u1")
        assert [f["object"] for f in facts if f["predicate"] == "tinggal di"] == ["Bandung"]
    finally:
        store.close()


def test_maybe_compact_serializes_per_channel(tmp_path, monkeypatch):
    store.init(str(tmp_path / "compact.db"))
    try:
        from utils import config
        monkeypatch.setattr(config, "SUMMARY_THRESHOLD", 4)
        monkeypatch.setattr(config, "SUMMARY_BATCH", 3)

        for i in range(4):
            store.store_message("ch_lock", "user", f"pesan nomor {i}", guild_id="g1", user_id="u1", author="A")

        llm_calls = []

        def slow_chat(messages, **kw):
            llm_calls.append(kw.get("model"))
            time.sleep(0.05)
            return "Ringkasan padat"

        monkeypatch.setattr(llm, "FAST_MODEL", "fast-compact")
        monkeypatch.setattr(llm, "chat", slow_chat)

        t1 = threading.Thread(target=brain.maybe_compact, args=("ch_lock",))
        t2 = threading.Thread(target=brain.maybe_compact, args=("ch_lock",))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Second thread re-checks unsummarized_count inside the lock and skips!
        assert llm_calls == ["fast-compact"]
        assert store.get_summary("ch_lock") == "Ringkasan padat"
    finally:
        store.close()


def test_build_messages_direct_vision(tmp_path):
    store.init(str(tmp_path / "vision.db"))
    try:
        store.store_message("chv", "user", "ini apa?", guild_id="g1", user_id="u1", author="Ichi")
        msgs = brain.build_messages(
            channel_id="chv",
            guild_id="g1",
            user_id="u1",
            current_text="ini apa?",
            image_data_uris=["data:image/png;base64,AAA", "data:image/jpeg;base64,BBB"],
        )
        last = msgs[-1]
        assert last["role"] == "user"
        assert isinstance(last["content"], list)
        assert last["content"][0]["type"] == "text"
        assert len(last["content"]) == 3
        assert last["content"][1]["image_url"]["url"] == "data:image/png;base64,AAA"
        assert last["content"][2]["image_url"]["url"] == "data:image/jpeg;base64,BBB"
    finally:
        store.close()


def test_handle_attachments_multiple_images(monkeypatch):
    described = []
    chat_calls = []

    monkeypatch.setattr(chatbot, "DIRECT_VISION", False)
    monkeypatch.setattr(chatbot, "get_image_description", lambda url, prompt: described.append(url) or f"desc:{url}")
    monkeypatch.setattr(store, "update_image_description", lambda iid, desc: None)

    cog = chat.ChatCog(bot=SimpleNamespace(user=None))

    async def fake_handle_chat(message, **kw):
        chat_calls.append(kw)

    monkeypatch.setattr(cog, "_handle_chat", fake_handle_chat)

    att1 = SimpleNamespace(filename="a.png", content_type="image/png", url="https://cdn.example/a.png")
    att2 = SimpleNamespace(filename="b.jpg", content_type="image/jpeg", url="https://cdn.example/b.jpg")
    msg = SimpleNamespace(content="bandingin dua ini", attachments=[att1, att2])

    asyncio.run(cog._handle_attachments(msg, [(att1, 1), (att2, 2)]))
    assert described == ["https://cdn.example/a.png", "https://cdn.example/b.jpg"]
    assert len(chat_calls) == 1
    assert "Gambar 1: a.png" in chat_calls[0]["image_context"]
    assert "Gambar 2: b.jpg" in chat_calls[0]["image_context"]


def test_urlreader_and_websearch_ttl_cache(monkeypatch):
    from services.chatbot import urlreader, websearch

    urlreader.clear_cache()
    page_calls = []
    monkeypatch.setattr(urlreader, "_read_page", lambda u: page_calls.append(u) or "isi halaman")
    assert urlreader.fetch_one("https://example.com/cached") == "isi halaman"
    assert urlreader.fetch_one("https://example.com/cached") == "isi halaman"
    assert len(page_calls) == 1

    urlreader.clear_cache()
    assert urlreader.fetch_one("https://example.com/cached") == "isi halaman"
    assert len(page_calls) == 2

    websearch.clear_cache()
    search_calls = []
    monkeypatch.setattr(
        websearch, "_search_searxng",
        lambda q, n: search_calls.append(q) or [{"title": "T", "url": "https://a.example", "body": "B"}],
    )
    monkeypatch.setattr(websearch, "_fetch_pages", lambda res, n: {})
    assert "B" in websearch.search("harga emas hari ini")
    assert "B" in websearch.search("  HARGA   emas hari ini ")
    assert len(search_calls) == 1


def test_persisted_model_and_backup_rotation(tmp_path):
    db_file = str(tmp_path / "unmei.db")
    store.init(db_file)
    try:
        llm.set_model("openai/gpt-4o-mini")
        assert store.get_setting("llm_model") == "openai/gpt-4o-mini"
        # Simulate restart
        llm._current_model = llm.MODEL
        assert llm.load_persisted_model() == "openai/gpt-4o-mini"
        llm.reset_model()
        assert store.get_setting("llm_model") is None
        assert llm.get_model() == llm.MODEL

        bdir = str(tmp_path / "backups")
        p1 = store.backup_db(bdir, keep=2)
        p2 = store.backup_db(bdir, keep=2)
        p3 = store.backup_db(bdir, keep=2)
        assert p1 and p2 and p3
        remaining = list((tmp_path / "backups").glob("unmei_*.db"))
        assert len(remaining) == 2
    finally:
        store.close()


def test_metrics_llm_tracking():
    from utils import metrics

    metrics.reset()
    metrics.record_llm(120.0, prompt_tokens=100, completion_tokens=50, ok=True)
    metrics.record_llm(280.0, prompt_tokens=0, completion_tokens=0, ok=False)
    snap = metrics.snapshot()["llm"]
    assert snap["calls"] == 2
    assert snap["errors"] == 1
    assert snap["prompt_tokens"] == 100
    assert snap["completion_tokens"] == 50
    assert snap["avg_latency_ms"] == 200.0
    assert snap["last_latency_ms"] == 280.0


def test_urlreader_blocks_ssrf_redirect(monkeypatch):
    import httpx
    from services.chatbot import urlreader

    monkeypatch.setattr(
        urlreader,
        "_is_public_host",
        lambda host: host == "public.example",
    )

    class _FakeResp:
        def __init__(self, status_code, headers=None, content=b""):
            self.status_code = status_code
            self.headers = headers or {}
            self.content = content
            self.encoding = "utf-8"

        @property
        def is_redirect(self):
            return 300 <= self.status_code < 400

        def raise_for_status(self):
            if self.status_code >= 400:
                raise httpx.HTTPStatusError("err", request=None, response=self)

    requested = []

    class _FakeClient:
        def __init__(self, **kwargs):
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            requested.append(url)
            return _FakeResp(302, headers={"location": "http://127.0.0.1:3002/secret"})

    monkeypatch.setattr(urlreader.httpx, "Client", _FakeClient)
    assert urlreader._read_page("https://public.example/start") is None
    assert requested == ["https://public.example/start"]


def test_llm_fallback_and_non_retryable_4xx(monkeypatch):
    import httpx
    from utils import metrics

    monkeypatch.setattr(llm, "FALLBACK_MODELS", ["fallback-model"])
    monkeypatch.setattr(llm, "_MAX_RETRIES", 3)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)

    seen_models = []

    class _FakeClient:
        def post(self, url, json=None, headers=None, timeout=None):
            seen_models.append(json["model"])
            req = httpx.Request("POST", url)
            if json["model"] == "primary-model":
                resp = httpx.Response(404, request=req)
                return resp
            return httpx.Response(
                200,
                request=req,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "ok from fallback"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

    monkeypatch.setattr(llm, "_get_client", lambda: _FakeClient())
    metrics.reset()
    msg = llm.chat_message([{"role": "user", "content": "hi"}], model="primary-model")
    assert msg == {"role": "assistant", "content": "ok from fallback"}
    # 404 is non-retryable, so primary-model is tried only ONCE before falling back.
    assert seen_models == ["primary-model", "fallback-model"]
    snap = metrics.snapshot()["llm"]
    assert snap["prompt_tokens"] == 10
    assert snap["completion_tokens"] == 5


def test_embeddings_backfill_missing(tmp_path, monkeypatch):
    from services.chatbot import embeddings

    store.init(str(tmp_path / "emb.db"))
    try:
        f1 = store.remember("user:1", "likes", "ramen", guild_id="g1")
        f2 = store.remember("user:1", "lives_in", "jakarta", guild_id="g1")
        store.set_fact_embedding(f1, [1.0, 0.0])

        missing = store.facts_without_embeddings(limit=10)
        assert [m["id"] for m in missing] == [f2]

        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-test")
        monkeypatch.setattr(embeddings, "embed_text", lambda text: [0.5, 0.5])
        count = embeddings.backfill_missing_embeddings(limit=10)
        assert count == 1
        assert store.facts_without_embeddings(limit=10) == []
    finally:
        store.close()


def test_chunk_text_preserves_code_fences():
    from cogs.chat import chunk_text

    body = "Intro\n\n```python\n" + "\n".join(f"x_{i} = {i}" for i in range(40)) + "\n```\nOutro"
    parts = chunk_text(body, width=120)
    assert len(parts) >= 3
    assert all(len(p) <= 120 for p in parts)
    for p in parts:
        # Every chunk should have balanced ``` fences.
        assert p.count("```") % 2 == 0
    assert parts[1].startswith("```python\n")


def test_tool_timeout_and_output_cap(monkeypatch):
    import time
    from services.chatbot import tools

    monkeypatch.setattr(tools, "_TOOL_TIMEOUT_S", 0.15)
    monkeypatch.setattr(tools, "_MAX_TOOL_RESULT_CHARS", 50)

    def _fake_exec(name, args_json, **kwargs):
        if name == "slow_tool":
            time.sleep(0.5)
            return "too late"
        return "x" * 200

    monkeypatch.setattr(tools, "_execute_tool", _fake_exec)

    captured_tool_msgs = []
    calls = {"n": 0}

    def _fake_chat(messages, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "t1", "type": "function", "function": {"name": "slow_tool", "arguments": "{}"}},
                    {"id": "t2", "type": "function", "function": {"name": "big_tool", "arguments": "{}"}},
                ],
            }
        captured_tool_msgs.extend(m for m in messages if m.get("role") == "tool")
        return {"role": "assistant", "content": "selesai"}

    monkeypatch.setattr(llm, "chat_message", _fake_chat)
    out = tools._generate_with_tools([{"role": "user", "content": "hi"}])
    assert out == "selesai"
    assert len(captured_tool_msgs) == 2
    assert "batas waktu" in captured_tool_msgs[0]["content"]
    assert "dipotong" in captured_tool_msgs[1]["content"]
    assert len(captured_tool_msgs[1]["content"]) < 100


def test_prompt_budget_trims_oldest_history_and_extra():
    from services.chatbot import brain

    sys_parts = ["persona", "extra " + "E" * 2000]
    history = [
        {"role": "user", "content": "old1 " + "A" * 600},
        {"role": "assistant", "content": "old2 " + "B" * 600},
        {"role": "user", "content": "latest question"},
    ]
    sp, hist = brain._apply_prompt_budget(sys_parts, history, extra_idx=1, budget=1000)
    assert len(hist) == 1
    assert hist[0]["content"] == "latest question"
    assert "konteks dipotong" in sp[1]


def test_logger_redacts_secrets(monkeypatch):
    from utils.logger import redact_secrets

    monkeypatch.setenv("LLM_API_KEY", "my-super-secret-api-key-999")
    raw = (
        "Authorization: Bearer abcdef1234567890 "
        "key=sk-or-v1-abcdef1234567890 "
        "url=https://api.telegram.org/bot12345678:AAH1234567890abcdefghij/sendMessage "
        "env=my-super-secret-api-key-999"
    )
    cleaned = redact_secrets(raw)
    assert "abcdef1234567890" not in cleaned
    assert "AAH1234567890abcdefghij" not in cleaned
    assert "my-super-secret-api-key-999" not in cleaned
    assert "[REDACTED]" in cleaned


def test_manage_persona_overlay_and_prompt(tmp_path):
    import json
    from memory import store
    from services.chatbot import brain, tools

    store.init(str(tmp_path / "persona_overlay.db"))
    try:
        # 1. DM user (guild_id=None) can set, show, and reset without admin
        res_set = tools._execute_tool(
            "manage_persona",
            json.dumps({"persona": "Berbicaralah seperti bajak laut yang ceria."}),
            guild_id=None,
            channel_id="dm-1",
            caller_user_id="u1",
            is_admin=False,
        )
        assert "berhasil disimpan" in res_set
        assert store.get_persona_overlay("dm-1") == "Berbicaralah seperti bajak laut yang ceria."
        assert store.get_persona_overlay("dm-2") is None

        # 2. build_messages injects overlay into system prompt for dm-1, not dm-2
        msgs_dm1 = brain.build_messages(
            channel_id="dm-1", guild_id=None, user_id="u1", current_text="halo"
        )
        assert "bajak laut yang ceria" in msgs_dm1[0]["content"]
        msgs_dm2 = brain.build_messages(
            channel_id="dm-2", guild_id=None, user_id="u2", current_text="halo"
        )
        assert "bajak laut yang ceria" not in msgs_dm2[0]["content"]

        # 3. Reset removes overlay
        res_reset = tools._execute_tool(
            "manage_persona",
            json.dumps({"reset": True}),
            guild_id=None,
            channel_id="dm-1",
            caller_user_id="u1",
            is_admin=False,
        )
        assert "direset" in res_reset
        assert store.get_persona_overlay("dm-1") is None

        # 4. In a server channel, non-admin is blocked from set/reset, admin is allowed
        res_denied = tools._execute_tool(
            "manage_persona",
            json.dumps({"persona": "tsundere"}),
            guild_id="g1",
            channel_id="c1",
            caller_user_id="u2",
            is_admin=False,
        )
        assert "admin" in res_denied.lower()
        assert store.get_persona_overlay("c1") is None

        res_admin = tools._execute_tool(
            "manage_persona",
            json.dumps({"persona": "tsundere"}),
            guild_id="g1",
            channel_id="c1",
            caller_user_id="u1",
            is_admin=True,
        )
        assert "berhasil disimpan" in res_admin
        assert store.get_persona_overlay("c1") == "tsundere"

        # Non-admin can still show
        res_show = tools._execute_tool(
            "manage_persona",
            json.dumps({"show": True}),
            guild_id="g1",
            channel_id="c1",
            caller_user_id="u2",
            is_admin=False,
        )
        assert "tsundere" in res_show
    finally:
        store.close()
