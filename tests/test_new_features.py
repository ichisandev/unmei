"""Tests for the new features in unmei-chan-v2.

Deterministic, offline (no network, no Discord connection, no real LLM calls).
"""

from datetime import datetime, timezone
import json

import pytest

from cogs import chat
from memory import store
from services.chatbot import brain, embeddings, media, regex, utilities
from utils import metrics


@pytest.fixture
def tmp_db(tmp_path):
    db_file = str(tmp_path / "test_unmei.db")
    store.init(db_file)
    yield db_file
    store.close()


# --------------------------------------------------------------------------- #
# Triggers, channel modes, and custom nicknames
# --------------------------------------------------------------------------- #

def test_should_engage_modes_and_triggers():
    assert chat.should_engage("halo biasa") is False
    assert chat.should_engage("hai mei") is True
    assert chat.should_engage("halo biasa", is_dm=True) is True
    assert chat.should_engage("halo biasa", is_mentioned=True) is True
    assert chat.should_engage("halo biasa", is_reply_to_bot=True) is True
    assert chat.should_engage("halo biasa", channel_mode="active") is True
    assert chat.should_engage("hai mei", is_mentioned=True, channel_mode="muted") is False
    assert chat.should_engage("halo bestie", nicknames=["bestie"]) is True
    assert chat.should_engage("hai mei", nicknames=["bestie"]) is False


def test_channel_mode_and_custom_nicknames_store(tmp_db):
    assert store.get_channel_mode("ch1") == "normal"
    store.set_channel_mode("ch1", "active", updated_by="admin1")
    assert store.get_channel_mode("ch1") == "active"
    store.set_channel_mode("ch1", "muted")
    assert store.get_channel_mode("ch1") == "muted"
    with pytest.raises(ValueError):
        store.set_channel_mode("ch1", "invalid")

    assert store.get_nicknames("g1") is None
    saved = store.set_nicknames("g1", ["Bestie", " Mei-Chan "], updated_by="admin1")
    assert saved == ["bestie", "mei-chan"]
    assert store.get_nicknames("g1") == ["bestie", "mei-chan"]
    assert store.clear_nicknames("g1") is True
    assert store.get_nicknames("g1") is None


def test_regex_custom_nicknames():
    import re
    pat = regex.get_regex(["c++bot", "bestie"])
    assert re.search(pat, "halo bestie apa kabar")
    assert not re.search(pat, "halo mei apa kabar")

    # Word-boundary regressions: prefixes/substrings and @mentions must NOT match regex
    pat_fi = regex.get_regex(["safi", "fi", "mei-chan", "mei"])
    for bad in ("fitur baru", "film bagus", "wifi rumah", "meja belajar", "@fi", "@safi", "@fitur", "user@fi.com"):
        assert not re.search(pat_fi, bad), f"Unexpected match on {bad!r}"
    for good in ("fi", "fi?", "fi, tolong dong", "halo fi!", "(mei)", "mei-chan bantu"):
        assert re.search(pat_fi, good), f"Expected match on {good!r}"


def test_channel_triggers_setting_and_should_engage(tmp_db):
    assert store.get_channel_triggers("ch1") == {"mention", "reply", "regex"}

    # Changing triggers preserves existing mode
    store.set_channel_mode("ch1", "normal")
    saved = store.set_channel_triggers("ch1", ["mention", "reply"], updated_by="admin1")
    assert saved == ["mention", "reply"]
    assert store.get_channel_triggers("ch1") == {"mention", "reply"}
    assert store.get_channel_mode("ch1") == "normal"

    # With only mention+reply: regex name call is ignored, mention & reply still work
    tr = store.get_channel_triggers("ch1")
    assert chat.should_engage("hai mei", triggers=tr) is False
    assert chat.should_engage("halo", is_mentioned=True, triggers=tr) is True
    assert chat.should_engage("halo", is_reply_to_bot=True, triggers=tr) is True

    # Mention only: reply & regex ignored
    assert chat.should_engage("hai mei", is_reply_to_bot=True, triggers={"mention"}) is False
    assert chat.should_engage("halo", is_mentioned=True, triggers={"mention"}) is True

    # DM always responds unless muted
    assert chat.should_engage("halo biasa", is_dm=True, triggers={"mention"}) is True

    # Invalid / empty trigger lists fail cleanly
    with pytest.raises(ValueError):
        store.set_channel_triggers("ch1", ["bogus"])
    with pytest.raises(ValueError):
        store.set_channel_triggers("ch1", [])

    # Reset restores all 3
    assert store.clear_channel_triggers("ch1") is True
    assert store.get_channel_triggers("ch1") == {"mention", "reply", "regex"}


# --------------------------------------------------------------------------- #
# Catch-up (/tldr) & chat history search
# --------------------------------------------------------------------------- #

def test_messages_since_and_search_history(tmp_db, monkeypatch):
    store.store_message("ch1", "user", "Budi main Elden Ring seru banget", guild_id="g1", user_id="u1", author="Budi")
    store.store_message("ch1", "user", "Siti lagi bikin kopi susu", guild_id="g1", user_id="u2", author="Siti")
    store.store_message("dm1", "user", "Rahasia DM soal Elden Ring", guild_id=None, user_id="u1", author="Budi")

    recent = store.messages_since("ch1", limit=10)
    assert len(recent) == 2
    assert recent[0]["author"] == "Budi"

    # Server search must NOT leak DM messages
    out = brain.search_history_tool(query="Elden Ring", channel_id="ch1", guild_id="g1")
    assert "Budi main Elden Ring" in out
    assert "Rahasia DM" not in out

    # Author filter
    out_author = brain.search_history_tool(author="Siti", channel_id="ch1", guild_id="g1")
    assert "kopi susu" in out_author
    assert "Elden Ring" not in out_author

    # Catch-up summarize
    monkeypatch.setattr(brain.llm, "chat", lambda msgs, timeout=90: "- Budi main Elden Ring\n- Siti bikin kopi")
    tldr = brain.summarize_catchup("ch1", limit=10)
    assert "Elden Ring" in tldr


# --------------------------------------------------------------------------- #
# Recurring reminders, natural time, timezones, briefings, birthdays
# --------------------------------------------------------------------------- #

def test_recurring_reminder_and_timezone(tmp_db):
    assert store.get_timezone("u1") == "Asia/Jakarta"
    store.set_timezone("u1", "Asia/Tokyo")
    assert store.get_timezone("u1") == "Asia/Tokyo"

    rid = store.add_reminder("u1", "ch1", "Minum vitamin", 1_700_000_000, guild_id="g1", recurrence="daily")
    due = store.due_reminders(now=1_700_000_100)
    assert len(due) == 1 and due[0]["recurrence"] == "daily"

    nxt = store.complete_reminder(rid, now=1_700_000_100)
    assert nxt == 1_700_000_000 + 86400
    assert store.due_reminders(now=1_700_000_200) == []
    assert len(store.list_reminders("u1")) == 1


def test_set_reminder_tool_with_natural_when_and_recurrence(tmp_db):
    store.set_timezone("u1", "Asia/Jakarta")
    res = chat._execute_tool(
        "set_reminder",
        json.dumps({"text": "Olahraga pagi", "when": "besok jam 8 pagi", "recurrence": "daily"}),
        guild_id="g1",
        caller_user_id="u1",
        channel_id="ch1",
    )
    assert "berulang daily" in res
    items = store.list_reminders("u1")
    assert len(items) == 1
    assert items[0]["recurrence"] == "daily"


def test_briefings_and_birthdays(tmp_db):
    bid = store.add_briefing("ch1", "berita AI", 7, 30, guild_id="g1", timezone="Asia/Jakarta")
    assert len(store.list_briefings(guild_id="g1")) == 1

    # 00:45 UTC == 07:45 WIB -> due!
    due = store.due_briefings(datetime(2026, 12, 3, 0, 45, tzinfo=timezone.utc))
    assert len(due) == 1 and due[0]["id"] == bid
    store.mark_briefing_ran(bid, due[0]["run_date"])
    assert store.due_briefings(datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)) == []
    assert store.delete_briefing(bid, guild_id="g1") is True

    store.set_birthday("g1", "u1", 12, 3, label="Mei", channel_id="ch1")
    assert len(store.due_birthdays(12, 3, 2026)) == 1
    store.mark_birthday_wished("g1", "u1", 2026)
    assert store.due_birthdays(12, 3, 2026) == []
    assert len(store.due_birthdays(12, 3, 2027)) == 1


# --------------------------------------------------------------------------- #
# Hybrid embeddings recall
# --------------------------------------------------------------------------- #

def test_hybrid_embeddings_recall(tmp_db, monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
    vectors = {
        "suka ramen": [1.0, 0.0],
        "hobi berenang": [0.0, 1.0],
        "pengen makan mie": [0.95, 0.05],
    }
    monkeypatch.setattr(embeddings, "embed_text", lambda text: vectors.get(text, [0.0, 0.0]))

    f1 = store.add_fact("user:u1", "suka", "ramen", guild_id="g1")
    f2 = store.add_fact("user:u2", "hobi", "berenang", guild_id="g1")
    embeddings.embed_fact_if_enabled(f1, "suka", "ramen")
    embeddings.embed_fact_if_enabled(f2, "hobi", "berenang")

    hits = embeddings.semantic_search_facts("pengen makan mie", guild_id="g1")
    assert len(hits) == 1
    assert hits[0]["object"] == "ramen"


# --------------------------------------------------------------------------- #
# Poll & Image tools, Utilities, Media, Feedback Inbox, Stats & Export
# --------------------------------------------------------------------------- #

def test_poll_and_image_tools_queue_pending_actions(monkeypatch):
    actions = []
    res = chat._execute_tool(
        "create_poll",
        json.dumps({"question": "Makan apa?", "options": ["Ramen", "Sushi"]}),
        pending_actions=actions,
    )
    assert "siap dikirim" in res
    assert len(actions) == 1 and actions[0]["type"] == "poll"
    assert len(actions[0]["choices"]) == 2

    monkeypatch.setattr(chat.generate_image, "generate_image_bytes", lambda prompt: (b"PNGDATA", "ok"))
    res_img = chat._execute_tool(
        "generate_image",
        json.dumps({"prompt": "a cute cat"}),
        pending_actions=actions,
    )
    assert "berhasil dibuat" in res_img
    assert len(actions) == 2 and actions[1]["type"] == "image" and actions[1]["bytes"] == b"PNGDATA"


def test_utilities_tools():
    assert "= 14" in utilities.calculate("2 + 3 * 4")
    assert "= 5" in utilities.calculate("sqrt(25)")
    assert "Gagal" in utilities.calculate("__import__('os').system('ls')")

    assert "100 C = 212 F" in utilities.convert_units(100, "c", "f")
    assert "1000 m" in utilities.convert_units(1, "km", "m")
    assert "Asia/Tokyo" in utilities.world_clock("tokyo", now_utc=datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc))
    assert utilities.parse_birthday_ddmm("03-12") == (12, 3)
    assert utilities.parse_birthday_ddmm("31-02") is None
    assert utilities.parse_hhmm("07:30") == (7, 30)
    assert utilities.parse_hhmm("25:00") is None


def test_media_classify_and_extract():
    assert media.classify_attachment("photo.png", "image/png") == "image"
    assert media.classify_attachment("voice-message.ogg", "audio/ogg") == "audio"
    assert media.classify_attachment("notes.md", "text/markdown") == "document"
    assert media.classify_attachment("archive.zip", "application/zip") == "other"
    assert media.extract_document_text(b"hello world", "notes.txt") == "hello world"


def test_feedback_inbox_and_stats_export(tmp_db, tmp_path, monkeypatch):
    fb_path = tmp_path / "feedback.json"
    monkeypatch.setenv("FEEDBACK_PATH", str(fb_path))
    chat._execute_tool("log_feedback", json.dumps({"suggestion": "Saran 1"}), author="A")
    chat._execute_tool("log_feedback", json.dumps({"suggestion": "Saran 2"}), author="B")
    assert len(chat.read_feedback()) == 2
    assert chat.clear_feedback(index=1) == 1
    assert [e["suggestion"] for e in chat.read_feedback()] == ["Saran 2"]
    assert chat.clear_feedback() == 1
    assert chat.read_feedback() == []

    metrics.reset()
    metrics.record_tool("calculate")
    snap = metrics.snapshot()
    assert snap["tools"]["calculate"] == 1

    store.remember("user:u1", "suka", "kopi", guild_id="g1")
    exp = store.export_user_memory("u1")
    assert exp["user_id"] == "u1" and len(exp["facts"]) == 1
    st = store.get_stats()
    assert st["facts_live"] >= 1


# --------------------------------------------------------------------------- #
# inspect_image tool (revisiting earlier pictures)
# --------------------------------------------------------------------------- #

def test_inspect_image_tool_lookup_refresh_and_privacy(tmp_db, monkeypatch):
    id1 = store.store_image(
        "ch1", "https://cdn.example.com/old1.png",
        guild_id="g1", message_id="m1", user_id="u1", author="Budi",
        filename="menu.png", caption="menu ramen",
    )
    id2 = store.store_image(
        "ch1", "https://cdn.example.com/old2.png",
        guild_id="g1", message_id="m2", user_id="u2", author="Siti",
        filename="cat.jpg", caption="kucing lucu",
    )
    dm_id = store.store_image(
        "dm1", "https://cdn.example.com/secret.png",
        guild_id=None, message_id="m3", user_id="u1", author="Budi",
        filename="secret.png", caption="foto pribadi",
    )

    seen_calls = []

    def fake_vision(url, question):
        seen_calls.append((url, question))
        return f"Terlihat: {url} ({question})"

    monkeypatch.setattr(chat.chatbot, "get_image_description", fake_vision)

    # 1. Default (offset=0) picks most recent image in channel and uses refresh callback
    def fake_refresh(ch_id, msg_id, fname, fallback):
        return f"https://cdn.example.com/fresh-{msg_id}.png"

    res = chat._execute_tool(
        "inspect_image",
        json.dumps({"question": "kucing warna apa?"}),
        guild_id="g1",
        channel_id="ch1",
        resolve_image_url=fake_refresh,
    )
    assert f"Gambar #{id2}" in res
    assert "fresh-m2.png" in res

    # 2. Filter by author picks Budi's image
    res_budi = chat._execute_tool(
        "inspect_image",
        json.dumps({"question": "harga ramen berapa?", "author": "Budi"}),
        guild_id="g1",
        channel_id="ch1",
    )
    assert f"Gambar #{id1}" in res_budi
    assert "old1.png" in res_budi

    # 3. Privacy guard: server context cannot inspect a DM image by ID
    res_leak = chat._execute_tool(
        "inspect_image",
        json.dumps({"question": "apa ini?", "image_id": dm_id}),
        guild_id="g1",
        channel_id="ch1",
    )
    assert "Tidak ditemukan" in res_leak

    # 4. SSRF guard on direct private URL
    res_ssrf = chat._execute_tool(
        "inspect_image",
        json.dumps({"question": "cek", "url": "http://127.0.0.1/secret.png"}),
        guild_id="g1",
        channel_id="ch1",
    )
    assert "diblokir" in res_ssrf

