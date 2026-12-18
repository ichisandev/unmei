"""Tests for the pure, non-Discord logic in the cogs layer.

Covers:
- the cooldown gating decision (``cogs.chat.should_respond``)
- the ``/remember`` text parsing helper (``cogs.memory.parse_remember``)

Deterministic; no network, no Discord connection.
"""

from cogs.chat import should_respond, chunk_text, COOLDOWN_SECONDS
from cogs.memory import parse_remember


# --------------------------------------------------------------------------- #
# Cooldown gating
# --------------------------------------------------------------------------- #

def test_should_respond_first_time():
    # Never answered before → always allowed.
    assert should_respond(None, 100.0) is True


def test_should_respond_within_cooldown_blocked():
    # 1s after last answer, default 3s window → blocked.
    assert should_respond(100.0, 101.0, cooldown=3.0) is False


def test_should_respond_after_cooldown_allowed():
    # Exactly at the window boundary → allowed.
    assert should_respond(100.0, 103.0, cooldown=3.0) is True
    # Well past the window → allowed.
    assert should_respond(100.0, 110.0, cooldown=3.0) is True


def test_should_respond_uses_default_window():
    base = 500.0
    assert should_respond(base, base + COOLDOWN_SECONDS - 0.01) is False
    assert should_respond(base, base + COOLDOWN_SECONDS) is True


# --------------------------------------------------------------------------- #
# /remember parsing
# --------------------------------------------------------------------------- #

def test_parse_remember_predicate_object():
    assert parse_remember("likes: sushi") == ("likes", "sushi")


def test_parse_remember_trims_whitespace():
    assert parse_remember("  favorite color :  blue ") == ("favorite color", "blue")


def test_parse_remember_freeform_becomes_note():
    assert parse_remember("suka main gitar") == ("note", "suka main gitar")


def test_parse_remember_first_colon_splits():
    # Only the first colon splits; the rest stays in the object.
    assert parse_remember("url: https://example.com") == ("url", "https://example.com")


def test_parse_remember_empty_predicate_falls_back_to_note():
    pred, obj = parse_remember(": orphaned")
    assert pred == "note"
    assert "orphaned" in obj


def test_parse_remember_empty_object_falls_back_to_note():
    pred, obj = parse_remember("label:")
    assert pred == "note"
    assert "label" in obj


def test_parse_remember_blank_returns_none():
    assert parse_remember("") is None
    assert parse_remember("   ") is None
    assert parse_remember(None) is None


# --------------------------------------------------------------------------- #
# Chunking
# --------------------------------------------------------------------------- #

def test_chunk_text_short_single_chunk():
    assert chunk_text("hi there") == ["hi there"]


def test_chunk_text_splits_long_text():
    text = "a" * 5000
    parts = chunk_text(text, width=1999)
    assert len(parts) >= 3
    assert all(len(p) <= 1999 for p in parts)
    assert "".join(parts) == text


def test_chunk_text_empty_yields_one_element():
    assert chunk_text("") == [""]


# --- reply fallback when original message is deleted ---

def test_reply_chunked_falls_back_to_send_when_reply_fails():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    import discord
    from cogs.chat import ChatCog

    resp = MagicMock(status=400, reason="Bad Request")
    msg = MagicMock()
    msg.reply = AsyncMock(side_effect=discord.HTTPException(resp, "Unknown message"))
    msg.channel.send = AsyncMock()
    asyncio.run(ChatCog(MagicMock())._reply_chunked(msg, "halo"))
    msg.channel.send.assert_awaited_once_with("halo")


# --- live status message (reasoning + tool calls) ---

def test_status_message_posted_then_edited_into_reply():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from cogs.chat import ChatCog

    cog = ChatCog(MagicMock())
    status_msg = MagicMock()
    status_msg.edit = AsyncMock()
    msg = MagicMock()
    msg.reply = AsyncMock(return_value=status_msg)
    msg.channel.send = AsyncMock()

    async def run():
        steps, status = asyncio.Queue(), {"msg": None}
        task = asyncio.create_task(cog._run_status(msg, steps, status))
        steps.put_nowait(["💭 need search", "🔎 Mencari: emas"])
        steps.put_nowait(["📖 Membaca: <https://x.id>"])
        steps.put_nowait(None)
        await task
        await cog._reply_chunked(msg, "jawaban", status=status["msg"])

    asyncio.run(run())
    msg.reply.assert_awaited_once_with("-# 💭 need search\n-# 🔎 Mencari: emas",
                                       mention_author=False)
    assert [c.kwargs["content"] for c in status_msg.edit.await_args_list] == [
        "-# 💭 need search\n-# 🔎 Mencari: emas\n-# 📖 Membaca: <https://x.id>",
        "jawaban",
    ]
    msg.channel.send.assert_not_awaited()


def test_reply_chunked_without_status_replies_normally():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock
    from cogs.chat import ChatCog

    msg = MagicMock()
    msg.reply = AsyncMock()
    asyncio.run(ChatCog(MagicMock())._reply_chunked(msg, "halo"))
    msg.reply.assert_awaited_once_with("halo", mention_author=False)


def test_describe_tool_call_lines():
    from cogs.chat import _describe_tool_call

    def call(name, args):
        return {"function": {"name": name, "arguments": args}}

    assert _describe_tool_call(call("web_search", '{"query": "emas"}')) == "🔎 Mencari: emas"
    assert _describe_tool_call(call("fetch_url", '{"url": "https://a.id"}')) == "📖 Membaca: <https://a.id>"
    assert _describe_tool_call(call("recall_memory", "{}")) == "🧠 Mengingat…"
    assert _describe_tool_call(call("web_search", "not json")) == "🔎 Mencari:"
