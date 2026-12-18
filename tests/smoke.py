"""Smoke test for the memory subsystem and chatbot wiring.

Exercises the real code paths with a stubbed LLM and fake Discord objects:
- persistence survives a simulated restart (store.close/init)
- per-guild persona override vs default
- fact extraction -> FTS5 keyword recall
- recursive compaction folds old messages into a summary
- the full chatbot.main flow replies, persists the turn, and learns a fact

Run: ./venv/bin/python tests/smoke.py
"""

import asyncio
import os
import tempfile
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Point the DB at a throwaway file BEFORE importing anything that connects.
_db = tempfile.mktemp(suffix=".db")
os.environ["MEMORY_DB_PATH"] = _db

from memory import store
from services.chatbot import brain, chatbot
from services.chatbot import llm as llm_mod

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}")


# --------------------------------------------------------------------------- #
# Stub the LLM so tests are deterministic and offline.
# --------------------------------------------------------------------------- #
_llm_mode = {"val": "chat"}


def fake_chat(messages, **kw):
    mode = _llm_mode["val"]
    if mode == "facts":
        return '[{"predicate": "suka", "object": "kopi"}, {"predicate": "tinggal di", "object": "Bandung"}]'
    if mode == "summary":
        return "Ringkasan: pengguna banyak membahas kopi dan kota Bandung."
    if mode == "chat":
        return "unmei-chan: Halo! Senang ngobrol lagi ☕"
    return "[]"


def fake_chat_message(messages, **kw):
    # No tool_calls → _generate_with_tools returns content on the first round.
    return {"role": "assistant", "content": fake_chat(messages, **kw), "tool_calls": None}


llm_mod.chat = fake_chat
llm_mod.chat_message = fake_chat_message
brain.llm.chat = fake_chat
import cogs.chat as _chatcog_mod
_chatcog_mod.llm.chat = fake_chat
_chatcog_mod.llm.chat_message = fake_chat_message


def main():
    store.init(_db)

    # 1. Episodic persistence + restart survival
    print("\n[1] persistence across restart")
    store.store_message("chan1", "user", "aku suka kopi", guild_id="g1", user_id="u1", author="ichi")
    store.store_message("chan1", "assistant", "mantap!", guild_id="g1")
    store.close()
    store.init(_db)  # simulate process restart
    msgs = store.recent_messages("chan1", 10)
    check("2 messages survived restart", len(msgs) == 2)
    check("order is oldest-first", msgs[0]["content"] == "aku suka kopi" and msgs[1]["role"] == "assistant")

    # 2. Persona: default vs per-guild override
    print("\n[2] persona override")
    default = brain.resolve_persona("g1")
    check("default persona used when none set", "Unmei-chan" in default)
    store.set_persona("g1", "Kamu adalah bot galak.", updated_by="u1")
    check("per-guild override takes precedence", brain.resolve_persona("g1") == "Kamu adalah bot galak.")
    check("other guild still gets default", "Unmei-chan" in brain.resolve_persona("g2"))
    store.clear_persona("g1")
    check("reset reverts to default", "Unmei-chan" in brain.resolve_persona("g1"))

    # 3. Fact extraction -> FTS5 recall
    print("\n[3] fact extraction + recall")
    _llm_mode["val"] = "facts"
    n = brain.extract_facts("u1", "g1", "aku suka kopi dan tinggal di Bandung")
    check("extracted 2 facts", n == 2)
    facts = store.facts_for("user:u1")
    check("facts stored for user", {f["object"] for f in facts} == {"kopi", "Bandung"})
    hits = store.search_facts("ada rekomendasi kopi enak?")
    check("FTS5 recalls 'kopi' from keyword query", any(h["object"] == "kopi" for h in hits))
    # supersede: changing a fact deprecates the old one
    store.add_fact("user:u1", "suka", "teh", guild_id="g1")
    likes = [f["object"] for f in store.facts_for("user:u1") if f["predicate"] == "suka"]
    check("supersede keeps only newest 'suka' value", likes == ["teh"])

    # 4. Context assembly includes persona + facts + buffer
    print("\n[4] context assembly")
    built = brain.build_messages(channel_id="chan1", guild_id="g1", user_id="u1",
                                 current_text="ngobrol soal kopi dong")
    sys_msg = built[0]["content"]
    check("system message carries persona", "Unmei-chan" in sys_msg)
    check("system message carries recalled facts", "Bandung" in sys_msg)
    check("recent buffer appended as turns", any(m["role"] == "user" for m in built[1:]))

    # 5. Compaction folds old messages into a summary
    print("\n[5] compaction")
    from utils import config
    for i in range(config.SUMMARY_THRESHOLD + 2):
        store.store_message("chan2", "user", f"pesan kopi nomor {i}", guild_id="g1", user_id="u1", author="ichi")
    _llm_mode["val"] = "summary"
    before = store.unsummarized_count("chan2")
    brain.maybe_compact("chan2")
    after = store.unsummarized_count("chan2")
    check("unsummarized count dropped after compaction", after < before)
    check("summary text persisted", "Ringkasan" in store.get_summary("chan2"))

    # 6. Full chat flow through the live ChatCog path
    print("\n[6] ChatCog end-to-end (reply + persist + cooldown)")
    import cogs.chat as chatcog

    sent = []
    replied = []

    class FakeTyping:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    class FakeChannel:
        id = 999
        def typing(self): return FakeTyping()
        async def send(self, content=None, **kw): sent.append(content)

    class FakeAuthor:
        id = 42
        bot = False
        def __str__(self): return "tester"

    class FakeGuild:
        id = 7

    class FakeMessage:
        def __init__(self, content):
            self.content = content
            self.attachments = []
            self.channel = FakeChannel()
            self.author = FakeAuthor()
            self.guild = FakeGuild()
            self.mentions = []
        async def reply(self, content=None, **kw): replied.append(content)
        async def send(self, content=None, **kw): sent.append(content)

    class FakeBotUser:
        id = 1

    class FakeBot:
        user = FakeBotUser()

    cog = chatcog.ChatCog(FakeBot())
    _llm_mode["val"] = "chat"

    async def run_flow():
        await cog.on_message(FakeMessage("mei-chan apa kabar?"))
        await asyncio.sleep(0.05)  # let background _learn run

    asyncio.run(run_flow())

    check("bot replied (via message.reply)", len(replied) == 1)
    check("name prefix stripped from reply", replied and not replied[0].startswith("unmei-chan:"))
    assistant_turns = [m for m in store.recent_messages("999", 10) if m["role"] == "assistant"]
    check("assistant turn persisted to memory", len(assistant_turns) == 1)
    check("user turn also persisted", any(m["role"] == "user" for m in store.recent_messages("999", 10)))

    # cooldown: an immediate second trigger from the same user is dropped
    replied.clear(); sent.clear()
    asyncio.run(cog.on_message(FakeMessage("mei-chan halo lagi")))
    check("second rapid message suppressed by cooldown", len(replied) == 0)

    # 7. New backend features: remember(), opt-out, decay labeling, pruning
    print("\n[7] remember / opt-out / decay / pruning")
    # explicit remember() is high-confidence and recalled plainly (no '(mungkin)')
    store.remember("user:u9", "bernama", "Sora", guild_id="g1")
    recall = brain._recall_block("u9", "siapa aku")
    check("remember() fact surfaces in recall", "Sora" in recall)
    check("high-confidence fact not marked tentative", "(mungkin) Sora" not in recall)
    # low-confidence fact is labeled tentative
    store.add_fact("user:u9", "suka", "durian", guild_id="g1", confidence=0.3)
    recall2 = brain._recall_block("u9", "aku suka apa")
    check("low-confidence fact marked (mungkin)", "(mungkin)" in recall2)
    # opt-out blocks extraction entirely
    store.set_optout("u9", True)
    check("is_optout reflects setting", store.is_optout("u9") is True)
    _llm_mode["val"] = "facts"
    n_optout = brain.extract_facts("u9", "g1", "aku tinggal di Bandung dan suka kopi")
    check("extract_facts stores nothing for opted-out user", n_optout == 0)
    store.set_optout("u9", False)
    check("opt back in", store.is_optout("u9") is False)
    # pruning: deletes only summarized rows (id <= covered_upto), keeps the rest,
    # and never touches facts. chan2 was compacted in section 5 (25 rows folded).
    facts_before = len(store.facts_for("user:u9"))
    chan2_before = len(store.recent_messages("chan2", 1000))
    pruned = store.prune_messages(max_age_days=-1, keep_per_channel=0)
    chan2_after = len(store.recent_messages("chan2", 1000))
    check("prune removed exactly the summarized rows", pruned == chan2_before - chan2_after and pruned > 0)
    check("prune kept the unsummarized tail", chan2_after > 0)
    check("pruning left facts intact", len(store.facts_for("user:u9")) == facts_before)

    store.close()
    os.remove(_db)
    for ext in ("-wal", "-shm"):
        if os.path.exists(_db + ext):
            os.remove(_db + ext)

    print(f"\n{'='*40}\n  {PASS} passed, {FAIL} failed\n{'='*40}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
