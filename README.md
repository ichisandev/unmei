# unmei-chan 🎀 (v2 — persistent memory)

A Discord companion bot powered by an OpenAI-compatible LLM. Unlike v1 (which
kept chat history in RAM and forgot everything on restart), **v2 remembers**:

- **Personality** — a persona that survives restarts and is customizable per
  server by admins via the `/persona` slash command.
- **Conversation** — full episodic history in SQLite, plus a rolling recursive
  summary so long-running channels stay in context without blowing the token
  budget. Old raw turns are pruned on a retention policy (facts/summaries kept).
- **Facts & topics** — durable facts about users ("suka kopi", "tinggal di
  Bandung") are extracted by the LLM and recalled on relevant later messages via
  SQLite FTS5 keyword search (no vector DB needed at this scale). Facts are
  ranked by confidence × recency; low-confidence ones are surfaced as tentative.
  Users can also teach facts explicitly (`/remember`) or opt out entirely
  (`/memory optout`).

## How memory works

Every turn the bot builds its prompt in a fixed order:

```
persona (per-guild override → default)
  → channel summary (long-term)
  → recalled facts (all about the speaker + FTS5 matches on the message)
  → recent raw buffer (last N turns)
  → current message
```

After replying it persists the turn and, in the background, (a) extracts durable
facts about the user and (b) compacts the channel once enough new messages
accumulate.

### Storage (single SQLite file)

| table | purpose |
|---|---|
| `messages` | episodic log of every turn (pruned on retention policy) |
| `channel_summary` | recursive rolling summary per channel |
| `facts` | subject/predicate/object knowledge + supersede chain, mirrored to a `facts_fts` FTS5 index |
| `persona` | per-guild system prompt (`''` = global override) |
| `prefs` | per-user preferences (memory opt-out) |

Recall is **FTS5 keyword search** — zero extra dependencies, deterministic, and
good enough at hobby scale. Add embeddings (`sqlite-vec`) only if you later see
conceptual-recall misses (query shares meaning but not keywords).

## Reading links

When a message is engaged, the model can call a `fetch_url` tool to read a link
(from the current message or an earlier one — history keeps past URLs). It
decides when a link is worth reading; it isn't fetched eagerly. Extraction
tries, in order:

1. **Static fetch + main-text** (httpx + trafilatura) — fast, covers normal pages.
2. **Open Graph / meta tags** — for JS pages that expose the post text in meta
   (Threads, Instagram, X share links).
3. **Headless browser render** (Playwright → a **Lightpanda** CDP sidecar) — last
   resort for JS-only pages, only if both above come up empty. Lightpanda is a
   lightweight headless browser (~16× less RAM than Chromium) run as a separate
   container; the bot connects over CDP. Enabled in compose (`ENABLE_BROWSER=1`,
   `LIGHTPANDA_CDP=ws://lightpanda:9222`); off for a bare `python main.py` run.

YouTube links use the transcript API. SSRF-guarded (private/loopback/metadata
hosts refused), bounded in size/time. Login-walled content (private posts,
comments behind auth) stays out of reach — the bot never logs in.

The `web_search` tool queries a private **SearXNG** sidecar first (config in
`searxng/settings.yml`, `SEARXNG_SECRET` in `.env`). If that fails it loads Bing
in Lightpanda, then tries `ddgs`. It returns each result's title, URL and
snippet, plus the extracted text of the top 2 result pages.

## Commands

Slash commands register the first time an owner runs the `!sync` prefix command
(syncing isn't done on every startup — that risks app-command rate-limit lockouts).

### Admin (guild Administrator / Manage-Server, or a `ADMIN_IDS` user)
| command | effect |
|---|---|
| `/persona set <text>` | set this server's persona |
| `/persona show` | print the active persona |
| `/persona reset` | revert to the default persona |
| `/channel mode <normal\|active\|muted>` | control how Unmei engages in a channel |
| `/channel status` | show current channel mode |
| `/nickname set <names>` | customize trigger nicknames per server |
| `/nickname show` / `reset` | inspect or reset custom nicknames |
| `/lore add\|list\|delete` | manage shared server lore facts |
| `/briefing add\|list\|remove` | schedule recurring topic briefings |
| `/feedback list\|clear` | inspect or clear user-logged feedback |
| `/stats` | show uptime, DB stats, and tool metrics |
| `/forget [user]` | delete stored facts for a user (self if omitted) |
| `!sync` | (owner only) register/refresh slash commands |

### Anyone
| command | effect |
|---|---|
| `/remember <text>` | teach a durable fact about yourself (`predicate: object` or free text) |
| `/memory show\|delete\|export` | view, delete, or export stored facts about you |
| `/memory optout` / `optin` | stop or resume automatic fact learning |
| `/tldr [count] [hours]` | summarize recent channel chat |
| `/reminders` / `/reminder cancel <id>` | list or cancel scheduled reminders |
| `/timezone <tz>` | set your timezone for reminders |
| `/birthday set\|list\|remove` | manage birthday reminders |

## Setup

```bash
python -m venv venv && source venv/bin/activate
pip install .
cp .env.example .env        # fill in DISCORD_TOKEN + LLM_* values
python main.py
```

Enable the **MESSAGE CONTENT INTENT** in the Discord Developer Portal (Bot tab →
Privileged Gateway Intents) — the ambient chat listener needs it.

### Docker (compose: bot + Lightpanda sidecar)

```bash
docker volume create unmei-v2-data   # one-time; compose expects it (external)
cp .env.example .env                 # fill in DISCORD_TOKEN + LLM_* values
docker compose up -d --build
```

This runs two containers: `unmei-chan` and a `lightpanda` headless-browser
sidecar (for JS-page rendering). The `unmei-v2-data` volume persists the memory
database across restarts. The bot reaches Lightpanda at `ws://lightpanda:9222`
over the private compose network.

## Configuration (`utils/config.py`)

| Parameter | Description | Default |
|---|---|---|
| `NICKNAME_LIST` | names that trigger the bot | `["unmei-chan", "mei-chan", "mei"]` |
| `RECENT_BUFFER` | raw turns kept in the live context | `20` |
| `SUMMARY_THRESHOLD` | unsummarized messages before compaction | `40` |
| `SUMMARY_BATCH` | oldest messages folded per compaction | `25` |
| `RETENTION_DAYS` | prune episodic rows older than this | `90` |
| `RETENTION_KEEP_PER_CHANNEL` | always keep this many recent rows per channel | `500` |
| `ADMIN_IDS` | user IDs with admin access | — |
| `DEFAULT_PERSONA` | fallback persona (overridable per guild) | — |

## Project structure

```
unmei-chan-v2/
├── main.py                       # commands.Bot entry point; loads cogs in setup_hook
├── cogs/
│   ├── chat.py                   # ChatCog: ambient listener, streaming reply, cooldown, multi-attachments, /tldr
│   ├── admin.py                  # AdminCog: /persona, /channel, /nickname, /feedback, /stats, !sync
│   ├── memory.py                 # MemoryCog: /remember, /forget, /memory, /lore, retention pruning
│   └── reminders.py              # RemindersCog: reminders, briefings, birthdays, /timezone
├── memory/
│   └── store.py                  # SQLite persistence (messages/summary/facts/images/reminders/briefings/birthdays + FTS5)
├── services/
│   ├── chatbot/
│   │   ├── brain.py              # context assembly, locked compaction, context-aware fact extraction, decay ranking
│   │   ├── chatbot.py            # shared vision + direct-vision + text helpers
│   │   ├── embeddings.py         # optional semantic recall embeddings
│   │   ├── llm.py                # pooled OpenAI-compatible client with SSE streaming, retries, and fast-model support
│   │   ├── media.py              # audio transcription & document extraction
│   │   ├── tools.py              # LLM tool schemas, parallel execution, and feedback log
│   │   ├── urlreader.py          # static fetch, OG meta, Lightpanda CDP, YouTube transcripts
│   │   ├── utilities.py          # calculator, unit converter, world clock, time parsing
│   │   ├── websearch.py          # SearXNG → Bing via Lightpanda → ddgs, top pages fetched
│   │   └── regex.py              # name-mention detection
│   └── embed_component/          # poll / image gen / bounding box
└── utils/                        # config (persona + knobs), intents, logger, metrics
```
