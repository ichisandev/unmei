# unmei-chan

A Discord companion bot for an OpenAI-compatible LLM (OpenRouter by default) with persistent memory in SQLite.

- **Persona** per server, set by admins with `/persona`, kept across restarts.
- **Conversation memory.** Full history in SQLite plus a rolling recursive summary, so long-running channels stay in context. Old raw turns are pruned by a retention policy; facts and summaries are kept.
- **Facts.** Durable facts about users ("suka kopi", "tinggal di Bandung") are extracted by the LLM and recalled with SQLite FTS5 keyword search. Facts are ranked by confidence and recency. Users can teach facts with `/remember` or opt out with `/memory optout`.
- **Tools.** Link reading, web search, deep research, reminders, scheduled tasks, polls, image generation, image/video/YouTube analysis, a calculator, unit conversion, world clock, a Python sandbox, stickers and GIFs. Schemas are in `services/chatbot/tools.py`.
- **Audio attachments** are transcribed through a Whisper-compatible endpoint (`AUDIO_*`).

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

Recall is FTS5 keyword search. Optional embedding recall is available by setting `EMBEDDING_MODEL` (`services/chatbot/embeddings.py`).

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
   lightweight headless browser run as a separate
   container; the bot connects over CDP. Enabled in compose (`ENABLE_BROWSER=1`,
   `LIGHTPANDA_CDP=ws://unmei-lightpanda:9222`); off for a bare `python main.py` run.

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

### Admin (guild Administrator / Manage-Server, or a user listed in `ADMIN_IDS` in `utils/config.py`)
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
| `/channel triggers` | choose how the bot is called in a channel |
| `/model show\|set\|reset` | view or change the active LLM (persisted across restarts) |
| `/feedback list\|clear` | inspect or clear user-logged feedback |
| `/stats` | show uptime, DB stats, and tool metrics |
| `/tasks list\|pause\|resume\|delete\|run` | manage scheduled tasks |
| `/forget [user]` | delete stored facts for a user (self if omitted) |
| `!sync` | (owner only) register/refresh slash commands |

### Anyone
| command | effect |
|---|---|
| `/remember <text>` | teach a durable fact about yourself (`predicate: object` or free text) |
| `/memory show\|delete\|export` | view, delete, or export stored facts about you |
| `/memory optout` / `optin` | stop or resume automatic fact learning |
| `/tldr [count] [hours]` | summarize recent channel chat |
| `/reminders` / `/reminder_cancel <id>` | list or cancel scheduled reminders |
| `/timezone <tz>` | set your timezone for reminders |
| `/birthday set\|list\|remove` | manage birthday reminders |

## Setup

Requires Python 3.10+ (the Docker image uses 3.12) and a Discord bot token.

```bash
python3 -m venv venv && source venv/bin/activate
pip install .
cp .env.example .env        # fill in DISCORD_TOKEN and the LLM_* values
python main.py
```

Enable the **Message Content Intent** in the Discord Developer Portal (Bot tab, Privileged Gateway Intents). The ambient chat listener needs it. After the first start, the bot owner runs `!sync` once to register slash commands.

### Docker

```bash
docker volume create unmei-v2-data   # one-time; compose declares it external
cp .env.example .env                 # fill in DISCORD_TOKEN, LLM_*, SEARXNG_SECRET
docker compose up -d --build
```

Compose starts four containers: `unmei-chan`, `unmei-lightpanda` (headless browser), `unmei-searxng` (private search) and `unmei-whisper` (speech-to-text, CPU). They share the `homelab-ai-net` network. `SEARXNG_SECRET` is required (generate one with `openssl rand -hex 32`). The `unmei-v2-data` volume holds the memory database at `/data`.

## Environment variables

See `.env.example` for the full annotated list.

| Variable | Purpose |
|---|---|
| `DISCORD_TOKEN` | Discord bot token (required) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Chat model endpoint (required) |
| `LLM_FAST_MODEL`, `LLM_FALLBACK_MODEL`, `LLM_STREAM` | Optional background model, fallbacks, SSE streaming |
| `VISION_*`, `DIRECT_VISION` | Image understanding; falls back to `LLM_*` |
| `IMAGE_*` | Image generation; blank disables it |
| `AUDIO_*` | Whisper-compatible transcription (compose defaults to `unmei-whisper`) |
| `VIDEO_*` | Video inspection model and limits |
| `EMBEDDING_MODEL` | Enables embedding recall when set |
| `MEMORY_DB_PATH` | SQLite file (Docker: `/data/unmei_memory.db`) |
| `ENABLE_BROWSER`, `LIGHTPANDA_CDP` | Lightpanda JS-page rendering |
| `SEARXNG_URL`, `SEARXNG_SECRET` | Private SearXNG sidecar |
| `ENABLE_PYTHON_SANDBOX` | `0` disables the Python sandbox tool |
| `GIPHY_API_KEY`, `TENOR_API_KEY` | GIF search for `send_gif` |
| `PASSIVE_FACT_EXTRACTION`, `FEEDBACK_PATH`, `LOG_LEVEL` | Misc tuning |

## Configuration (`utils/config.py`)

| Parameter | Description | Default |
|---|---|---|
| `NICKNAME_LIST` | names that trigger the bot | `["unmei-chan", "mei-chan", "mei"]` |
| `RECENT_BUFFER` | raw turns kept in the live context | `20` |
| `SUMMARY_THRESHOLD` | unsummarized messages before compaction | `40` |
| `SUMMARY_BATCH` | oldest messages folded per compaction | `25` |
| `RETENTION_DAYS` | prune episodic rows older than this | `90` |
| `RETENTION_KEEP_PER_CHANNEL` | always keep this many recent rows per channel | `500` |
| `ADMIN_IDS` | Discord user IDs with admin access (hard-coded list; edit before deploying) | one ID |
| `DEFAULT_PERSONA` | fallback persona (overridable per guild) | — |

## Project structure

```
main.py                  commands.Bot entry point; loads cogs in setup_hook
cogs/                    chat.py, admin.py, memory.py, reminders.py
memory/store.py          SQLite persistence (messages, summary, facts + FTS5, reminders, briefings, birthdays)
services/chatbot/        brain, chatbot, llm client, tools, urlreader, websearch, media, video,
                         embeddings, scheduler, power_tools, utilities, regex
services/embed_component/  poll, image generation, bounding box
utils/                   config (persona and limits), intents, logger, metrics
searxng/settings.yml     SearXNG sidecar config
tests/                   pytest suite
```

## Tests

```bash
pytest
```

## License

[MIT](LICENSE). Copyright (c) 2026 Muhammad Nur Ichsan.
