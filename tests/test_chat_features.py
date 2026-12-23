"""Unit tests for new ChatCog tools and reply-context extraction.

Covers:
- ``web_search`` tool dispatch and empty-result handling
- ``set_reminder`` validation and ``store.add_reminder`` dispatch
- ``log_feedback`` JSON creation and thread-safe appending via ``FEEDBACK_PATH``
- ``_extract_reply_context`` with resolved messages, fetch fallback, and None
- ``_generate_with_tools`` advertising all registered tools

Deterministic; no network, no Discord connection, no LLM API calls.
"""

import asyncio
from datetime import datetime
import json
from types import SimpleNamespace

from cogs import chat


# --------------------------------------------------------------------------- #
# web_search tool
# --------------------------------------------------------------------------- #

def test_execute_tool_web_search(monkeypatch):
    seen_queries = []

    def fake_search(query, max_results=3):
        seen_queries.append(query)
        return "[Berita]\nHasil pencarian terbaru"

    monkeypatch.setattr(chat.websearch, "search", fake_search)

    res = chat._execute_tool("web_search", json.dumps({"query": "cuaca jakarta"}))
    assert seen_queries == ["cuaca jakarta"]
    assert res == "[Berita]\nHasil pencarian terbaru"


def test_execute_tool_web_search_empty_result(monkeypatch):
    monkeypatch.setattr(chat.websearch, "search", lambda query, max_results=3: None)

    res = chat._execute_tool("web_search", json.dumps({"query": "tidak ada"}))
    assert res == "Tidak ditemukan hasil pencarian."


# --------------------------------------------------------------------------- #
# set_reminder tool
# --------------------------------------------------------------------------- #

def test_execute_tool_set_reminder_validates_delay(monkeypatch):
    calls = []
    monkeypatch.setattr(
        chat.store,
        "add_reminder",
        lambda **kwargs: calls.append(kwargs) or 1,
        raising=False,
    )

    for bad_delay in (0, -5, "sepuluh", True, chat._MAX_REMINDER_MINUTES + 1):
        res = chat._execute_tool(
            "set_reminder",
            json.dumps({"text": "minum air", "delay_minutes": bad_delay}),
            guild_id="g1",
            caller_user_id="u1",
            channel_id="c1",
        )
        assert calls == []
        assert "#" not in res
        assert len(res) > 0


def test_execute_tool_set_reminder_schedules(monkeypatch):
    captured = {}

    def fake_add_reminder(*, user_id, channel_id, text, remind_at, guild_id=None):
        captured.update(
            user_id=user_id,
            channel_id=channel_id,
            text=text,
            remind_at=remind_at,
            guild_id=guild_id,
        )
        return 42

    monkeypatch.setattr(chat.store, "add_reminder", fake_add_reminder, raising=False)
    monkeypatch.setattr(chat.time, "time", lambda: 1_700_000_000.0)

    res = chat._execute_tool(
        "set_reminder",
        json.dumps({"text": "matikan kompor", "delay_minutes": 10}),
        guild_id="g1",
        caller_user_id="u1",
        channel_id="c1",
    )

    expected_ts = 1_700_000_600
    assert captured == {
        "user_id": "u1",
        "channel_id": "c1",
        "text": "matikan kompor",
        "remind_at": expected_ts,
        "guild_id": "g1",
    }
    assert "#42" in res
    assert f"<t:{expected_ts}:R>" in res


# --------------------------------------------------------------------------- #
# log_feedback tool
# --------------------------------------------------------------------------- #

def test_execute_tool_log_feedback_creates_and_appends(tmp_path, monkeypatch):
    feedback_file = tmp_path / "nested" / "feedback.json"
    monkeypatch.setenv("FEEDBACK_PATH", str(feedback_file))

    res1 = chat._execute_tool(
        "log_feedback",
        json.dumps({"suggestion": "Tambah fitur pengingat harian"}),
        guild_id="g1",
        caller_user_id="u1",
        channel_id="c1",
        author="Alice",
    )
    assert "feature" in res1

    res2 = chat._execute_tool(
        "log_feedback",
        json.dumps({"suggestion": "Perbaiki format balasan", "category": "bug"}),
        guild_id=None,
        caller_user_id="u2",
        channel_id="dm1",
        author="Bob",
    )
    assert "bug" in res2

    entries = json.loads(feedback_file.read_text(encoding="utf-8"))
    assert len(entries) == 2

    first, second = entries
    assert first["user_id"] == "u1"
    assert first["author"] == "Alice"
    assert first["guild_id"] == "g1"
    assert first["channel_id"] == "c1"
    assert first["category"] == "feature"
    assert first["suggestion"] == "Tambah fitur pengingat harian"
    datetime.fromisoformat(first["timestamp"])

    assert second["user_id"] == "u2"
    assert second["author"] == "Bob"
    assert second["guild_id"] is None
    assert second["channel_id"] == "dm1"
    assert second["category"] == "bug"
    assert second["suggestion"] == "Perbaiki format balasan"
    datetime.fromisoformat(second["timestamp"])


# --------------------------------------------------------------------------- #
# _extract_reply_context
# --------------------------------------------------------------------------- #

def test_extract_reply_context_none_when_no_reference():
    msg = SimpleNamespace(reference=None)
    assert asyncio.run(chat._extract_reply_context(msg)) is None


def test_extract_reply_context_uses_resolved_message():
    resolved = SimpleNamespace(
        author=SimpleNamespace(display_name="Budi"),
        content="Aku lagi belajar Python.",
        attachments=[SimpleNamespace(url="https://cdn.example.com/code.png")],
    )
    msg = SimpleNamespace(
        reference=SimpleNamespace(message_id=12345, resolved=resolved),
        channel=SimpleNamespace(),
    )

    ctx = asyncio.run(chat._extract_reply_context(msg))
    assert ctx == (
        "### Pesan yang dibalas pengguna\n"
        "Budi: Aku lagi belajar Python.\n"
        "[Attachment: https://cdn.example.com/code.png]"
    )


def test_extract_reply_context_falls_back_to_fetch_message():
    fetched = SimpleNamespace(
        author="Siti#0001",
        content="Jangan lupa rapat jam 3.",
        attachments=[],
    )

    async def fake_fetch(message_id):
        assert message_id == 999
        return fetched

    msg = SimpleNamespace(
        reference=SimpleNamespace(message_id=999, resolved=None),
        channel=SimpleNamespace(fetch_message=fake_fetch),
    )

    ctx = asyncio.run(chat._extract_reply_context(msg))
    assert ctx == "### Pesan yang dibalas pengguna\nSiti#0001: Jangan lupa rapat jam 3."


def test_extract_reply_context_handles_fetch_failure():
    async def failing_fetch(message_id):
        raise RuntimeError("missing access")

    msg = SimpleNamespace(
        reference=SimpleNamespace(message_id=999, resolved=None),
        channel=SimpleNamespace(fetch_message=failing_fetch),
    )

    assert asyncio.run(chat._extract_reply_context(msg)) is None


# --------------------------------------------------------------------------- #
# _generate_with_tools
# --------------------------------------------------------------------------- #

def test_generate_with_tools_advertises_all_tools(monkeypatch):
    advertised = []

    def fake_chat_message(convo, tools=None):
        advertised.append([t["function"]["name"] for t in (tools or [])])
        return {"content": "Halo!"}

    monkeypatch.setattr(chat.llm, "chat_message", fake_chat_message)

    reply = chat._generate_with_tools(
        [{"role": "user", "content": "halo"}],
        guild_id="g1",
        caller_user_id="u1",
        channel_id="c1",
        author="Alice",
    )

    assert reply == "Halo!"
    assert advertised == [[
        "fetch_url",
        "recall_memory",
        "web_search",
        "set_reminder",
        "log_feedback",
        "search_history",
        "create_poll",
        "generate_image",
        "calculate",
        "convert_units",
        "world_clock",
        "inspect_image",
        "inspect_video",
        "analyze_youtube",
        "deep_research",
        "run_python_sandbox",
        "export_file",
        "schedule_task",
        "manage_scheduled_tasks",
        "send_sticker",
        "send_gif",
        "delete_my_message",
        "manage_persona",
    ]]


def test_generate_with_tools_final_round_answers_after_empty_searches(monkeypatch):
    # Both tool rounds search and come back empty; the final round must still
    # produce text, and must be told to answer instead of being left silent.
    calls = []

    def fake_chat_message(convo, tools=None):
        calls.append((tools, convo))
        if tools:
            return {"content": "", "tool_calls": [{
                "id": f"c{len(calls)}",
                "function": {"name": "web_search", "arguments": '{"query": "cuaca bandung"}'},
            }]}
        return {"content": "Aku nggak menemukan info cuacanya."}

    monkeypatch.setattr(chat.llm, "chat_message", fake_chat_message)
    monkeypatch.setattr(chat.websearch, "search", lambda query, max_results=3: None)

    reply = chat._generate_with_tools([{"role": "user", "content": "cuaca bandung?"}])

    assert reply == "Aku nggak menemukan info cuacanya."
    assert len(calls) == chat._MAX_TOOL_ROUNDS + 1
    final_tools, final_convo = calls[-1]
    assert final_tools is None
    assert final_convo[-1] is chat._ANSWER_NOW


def test_generate_with_tools_reports_steps(monkeypatch):
    calls = []

    def fake_chat_message(convo, tools=None):
        calls.append(1)
        if len(calls) == 1:
            return {"content": "", "reasoning_content": "Need web search.", "tool_calls": [{
                "id": "c1",
                "function": {"name": "web_search", "arguments": '{"query": "emas"}'},
            }]}
        return {"content": "Harganya naik.", "reasoning_content": "Answer now."}

    monkeypatch.setattr(chat.llm, "chat_message", fake_chat_message)
    monkeypatch.setattr(chat.websearch, "search", lambda query, max_results=3: "hasil")

    steps = []
    reply = chat._generate_with_tools(
        [{"role": "user", "content": "emas?"}],
        on_step=lambda reasoning, tool_calls: steps.append(
            (reasoning, [c["function"]["name"] for c in tool_calls])),
    )

    assert reply == "Harganya naik."
    # Only tool rounds are reported; the final answer's reasoning is not.
    assert steps == [("Need web search.", ["web_search"])]
