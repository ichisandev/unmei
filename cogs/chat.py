"""ChatCog: ambient LLM listener as a discord.py cog.

Replicates the router's routing logic (ignore self/bots, engage only on a
nickname match, dispatch poll / image / chat) plus:

- per-user cooldown gating (#3)
- ``message.reply`` for the first chunk, ``channel.send`` for continuations (#2)
- vision-with-memory: image chat goes through persona + memory + persistence (#7)
- streaming progressive edits, multi-attachment support, and passive compaction

Tool schemas and execution live in ``services.chatbot.tools`` and are
re-exported here for backwards compatibility.
"""

import asyncio
import io
import os
import re
import textwrap
import time

import discord
from discord import app_commands
from discord.ext import commands

from utils import config, metrics
from utils.logger import logger
from services.chatbot import brain, chatbot, llm, media, regex, tools, urlreader, utilities, video, websearch
from services.chatbot.tools import (  # noqa: F401 - re-exported for backwards compatibility
    _ALL_TOOLS,
    _ANSWER_NOW,
    _CALCULATE_TOOL,
    _CONVERT_UNITS_TOOL,
    _CREATE_POLL_TOOL,
    _DEFAULT_FEEDBACK_PATH,
    _FEEDBACK_LOCK,
    _FEEDBACK_TOOL,
    _FETCH_TOOL,
    _GENERATE_IMAGE_TOOL,
    _INSPECT_IMAGE_TOOL,
    _MAX_REMINDER_MINUTES,
    _MAX_TOOL_ROUNDS,
    _POLL_NUMBER_EMOJIS,
    _RECALL_TOOL,
    _REMINDER_TOOL,
    _SEARCH_HISTORY_TOOL,
    _STATUS_ARG_CHARS,
    _STATUS_REASONING_CHARS,
    _WEB_SEARCH_TOOL,
    _WORLD_CLOCK_TOOL,
    _append_feedback,
    _describe_tool_call,
    _execute_tool,
    _generate_with_tools,
    _get_feedback_path,
    _short,
    clear_feedback,
    read_feedback,
)
from services.embed_component import poll, generate_image, generate_bounding_box
from memory import store

# --------------------------------------------------------------------------- #
# Config constants
# --------------------------------------------------------------------------- #

#: Per-user cooldown window, in seconds. A user who sends a second triggering
#: message within this window is silently ignored (no reply) to curb spam/cost.
COOLDOWN_SECONDS = 3.0

#: Discord hard limit per message. We wrap below it to leave room for safety.
_CHUNK_WIDTH = 1999

#: Minimum interval between streaming status edits (seconds) to avoid Discord rate limits.
_STREAM_EDIT_INTERVAL = 1.0

#: Cap attachments processed in a single message.
_MAX_ATTACHMENTS = 4

#: Whether non-engaged channel messages also run gated fact extraction in background.
PASSIVE_FACT_EXTRACTION = os.environ.get("PASSIVE_FACT_EXTRACTION", "1").strip().lower() not in ("0", "false", "no")


# --------------------------------------------------------------------------- #
# Pure helpers (unit-tested)
# --------------------------------------------------------------------------- #

def should_respond(last_ts, now, cooldown=COOLDOWN_SECONDS) -> bool:
    """Return True if a user may be answered now, given their last-answered
    timestamp (``None`` if never) and the current monotonic ``now``.

    Pure and deterministic: no Discord, no clock reads.
    """
    if last_ts is None:
        return True
    return (now - last_ts) >= cooldown


def chunk_text(text, width=_CHUNK_WIDTH):
    """Split ``text`` into Discord-sized chunks, preferring paragraph/line breaks
    and cleanly closing/reopening fenced code blocks across chunk boundaries.

    Returns a list with at least one (possibly empty) element.
    """
    if not text or len(text) <= width:
        return [text]

    chunks: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= width:
            chunks.append(remaining)
            break

        has_fence = "```" in remaining[:width]
        limit = max(1, width - 4) if has_fence else width
        window = remaining[:limit]

        cut = window.rfind("\n\n")
        if cut >= limit // 2:
            cut += 2
        else:
            nl = window.rfind("\n")
            if nl > 0:
                cut = nl + 1
            else:
                sp = window.rfind(" ")
                cut = (sp + 1) if sp > 0 else limit

        piece = remaining[:cut]
        rest = remaining[cut:]

        # Track whether `piece` ends inside an unclosed ``` code fence.
        open_fence: str | None = None
        if has_fence:
            for line in piece.splitlines():
                stripped = line.strip()
                if stripped.startswith("```"):
                    if open_fence is None:
                        open_fence = stripped[:32]
                    else:
                        open_fence = None

        if open_fence is not None and rest:
            piece = piece.rstrip("\n") + "\n```"
            remaining = f"{open_fence}\n" + rest.lstrip("\n")
        else:
            remaining = rest

        chunks.append(piece)

    return chunks or [text]


def should_engage(
    content: str,
    *,
    is_dm: bool = False,
    is_mentioned: bool = False,
    is_reply_to_bot: bool = False,
    channel_mode: str = "normal",
    nicknames=None,
    triggers=None,
) -> bool:
    """Pure trigger decision: decide whether the bot should reply to a message."""
    if channel_mode == "muted":
        return False
    if channel_mode == "active":
        return True
    if is_dm:
        return True
    active = store.DEFAULT_CHANNEL_TRIGGERS if triggers is None else {str(t).lower() for t in triggers}
    if "mention" in active and is_mentioned:
        return True
    if "reply" in active and is_reply_to_bot:
        return True
    if "regex" in active and re.search(regex.get_regex(nicknames), (content or "").lower()):
        return True
    return False


def _status_text(lines) -> str:
    """Render status lines as Discord subtext (``-#``), capped to a message."""
    body = "\n".join(f"-# {line}" for line in lines)
    return body[-1900:]


async def _extract_reply_context(message) -> str | None:
    """Resolve the Discord message being replied to, if any, into prompt context."""
    ref = getattr(message, "reference", None)
    if not ref or not getattr(ref, "message_id", None):
        return None

    resolved = getattr(ref, "resolved", None)
    deleted_cls = getattr(discord, "DeletedReferencedMessage", ())
    is_usable = (
        isinstance(resolved, discord.Message)
        or (
            resolved is not None
            and not isinstance(resolved, deleted_cls)
            and hasattr(resolved, "author")
            and hasattr(resolved, "content")
        )
    )
    if not is_usable:
        try:
            resolved = await message.channel.fetch_message(ref.message_id)
        except Exception:  # noqa: BLE001
            return None

    if resolved is None:
        return None

    author_obj = getattr(resolved, "author", None)
    if isinstance(author_obj, str):
        author = author_obj
    elif author_obj is not None and isinstance(getattr(author_obj, "display_name", None), str):
        author = author_obj.display_name
    elif author_obj is not None:
        author = str(author_obj).split("#")[0]
    else:
        author = "Seseorang"

    content = (getattr(resolved, "content", None) or "").strip()
    attachments = getattr(resolved, "attachments", None) or []
    att_labels = []
    for att in attachments:
        url = getattr(att, "url", None)
        if not url:
            continue
        kind = media.classify_attachment(getattr(att, "filename", ""), getattr(att, "content_type", None))
        if kind == "video":
            att_labels.append(f"[Video attachment: {url} — gunakan tool inspect_video]")
        else:
            att_labels.append(f"[Attachment: {url}]")

    if not content and not att_labels:
        return None

    parts = [content] if content else []
    parts.extend(att_labels)
    body = "\n".join(parts)
    return f"### Pesan yang dibalas pengguna\n{author}: {body}"


# --------------------------------------------------------------------------- #
# Cog
# --------------------------------------------------------------------------- #

class ChatCog(commands.Cog):
    """Ambient chat: listens to every message and engages when named."""

    def __init__(self, bot):
        self.bot = bot
        # user_id -> last monotonic timestamp we answered them.
        self._last_answered: dict[int, float] = {}

    # ---- routing -------------------------------------------------------- #

    @commands.Cog.listener("on_message")
    async def on_message(self, message):
        # Ignore ourselves and other bots.
        if message.author.bot or (self.bot.user and message.author.id == self.bot.user.id):
            return

        user_message = str(message.content)
        guild_id = str(message.guild.id) if message.guild else None
        channel_id = str(message.channel.id)
        author_name = str(message.author).split("#")[0]

        recorded_image_ids: list[tuple[object, int]] = []
        recorded_video_ids: list[tuple[object, int]] = []
        if message.attachments:
            media_tags = []
            for att in message.attachments:
                fname = getattr(att, "filename", "") or "attachment"
                ctype = getattr(att, "content_type", None)
                kind = media.classify_attachment(fname, ctype)
                if kind == "image" and getattr(att, "url", None):
                    iid = store.store_image(
                        channel_id,
                        att.url,
                        guild_id=guild_id,
                        message_id=str(getattr(message, "id", "")) or None,
                        user_id=str(message.author.id),
                        author=author_name,
                        filename=fname,
                        caption=user_message.strip() or None,
                    )
                    recorded_image_ids.append((att, iid))
                    media_tags.append(f"[gambar #{iid}: {fname}]")
                elif kind == "video" and getattr(att, "url", None):
                    vid = store.store_video(
                        channel_id,
                        att.url,
                        guild_id=guild_id,
                        message_id=str(getattr(message, "id", "")) or None,
                        user_id=str(message.author.id),
                        author=author_name,
                        filename=fname,
                        caption=user_message.strip() or None,
                    )
                    recorded_video_ids.append((att, vid))
                    media_tags.append(f"[video #{vid}: {fname}]")
            if media_tags:
                user_message = (user_message + " " + " ".join(media_tags)).strip()
            else:
                user_message += " *mengirim attachment*"

        # Persist every human turn for memory, even if the bot isn't named.
        store.store_message(
            channel_id, "user", user_message,
            guild_id=guild_id,
            user_id=str(message.author.id),
            author=author_name,
        )

        # Engage on DM, @mention, reply-to-bot, custom nickname, or 'active' channel mode
        # (unless channel is 'muted').
        channel_mode = store.get_channel_mode(channel_id)
        channel_triggers = store.get_channel_triggers(channel_id)
        nicknames = store.get_nicknames(guild_id) if guild_id else None
        is_dm = message.guild is None
        is_reply_to_bot = await self._is_reply_to_bot(message)
        bot_id = getattr(self.bot.user, "id", None)
        raw_content = str(message.content)
        explicit_mention = bool(
            bot_id and (f"<@{bot_id}>" in raw_content or f"<@!{bot_id}>" in raw_content)
        )
        in_mentions = bool(self.bot.user and self.bot.user in getattr(message, "mentions", ()))
        is_mentioned = explicit_mention or (in_mentions and not is_reply_to_bot)

        if not should_engage(
            user_message,
            is_dm=is_dm,
            is_mentioned=is_mentioned,
            is_reply_to_bot=is_reply_to_bot,
            channel_mode=channel_mode,
            nicknames=nicknames,
            triggers=channel_triggers,
        ):
            # Passive background compaction + optional gated fact extraction.
            if channel_mode != "muted":
                asyncio.create_task(
                    self._passive_learn(str(message.author.id), guild_id, str(message.content), channel_id)
                )
            return

        # Per-user cooldown: silently drop rapid repeats.
        now = time.monotonic()
        last = self._last_answered.get(message.author.id)
        if not should_respond(last, now):
            return
        self._last_answered[message.author.id] = now

        try:
            if message.attachments:
                await self._handle_attachments(message, recorded_image_ids, recorded_video_ids)
            else:
                await self._handle_chat(message)
        except Exception:  # noqa: BLE001
            metrics.record_event("chat_error")
            logger.error("ChatCog error: %s", _trace())
            try:
                await message.channel.send("Maaf, terjadi kesalahan 😔")
            except Exception:  # noqa: BLE001
                pass

    async def _is_reply_to_bot(self, message) -> bool:
        if not self.bot.user:
            return False
        ref = getattr(message, "reference", None)
        if not ref or not getattr(ref, "message_id", None):
            return False
        resolved = getattr(ref, "resolved", None)
        if resolved is None:
            try:
                resolved = await message.channel.fetch_message(ref.message_id)
            except Exception:  # noqa: BLE001
                return False
        author = getattr(resolved, "author", None)
        return bool(author and getattr(author, "id", None) == self.bot.user.id)

    # ---- chat ----------------------------------------------------------- #

    async def _handle_chat(
        self,
        message,
        *,
        image_context=None,
        attachment_context=None,
        image_data_uris=None,
    ):
        """Build a memory-backed prompt, reply in character, persist the turn,
        and learn facts in the background.
        """
        channel_id = str(message.channel.id)
        guild_id = str(message.guild.id) if message.guild else None
        user_id = str(message.author.id)
        author = str(message.author).split("#")[0]
        user_text = str(message.content)

        extra_parts = []
        if image_context:
            extra_parts.append(f"### Deskripsi gambar yang dikirim pengguna\n{image_context}")
        if attachment_context:
            extra_parts.append(attachment_context)
        reply_context = await _extract_reply_context(message)
        if reply_context:
            extra_parts.append(reply_context)
        urls = urlreader.extract_urls(user_text)
        if urls:
            extra_parts.append(
                "### Link dari pengguna\nPengguna menyertakan link: "
                + ", ".join(urls)
                + ". Gunakan fetch_url untuk artikel/halaman web, analyze_youtube untuk transkrip YouTube panjang, "
                "atau inspect_video(url=...) untuk link video (TikTok, Instagram Reels, X/Twitter, Reddit, atau pertanyaan visual YouTube)."
            )
        extra_context = "\n\n".join(extra_parts) if extra_parts else None

        channel_names: dict[str, str] = {}
        guild_stickers: list[dict] = []
        if message.guild is not None:
            me = getattr(message.guild, "me", None)
            for ch in getattr(message.guild, "text_channels", None) or []:
                if me is not None:
                    try:
                        if not ch.permissions_for(me).read_message_history:
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                channel_names[str(ch.id)] = getattr(ch, "name", str(ch.id))
            cur_cname = getattr(message.channel, "name", None)
            if cur_cname:
                channel_names.setdefault(channel_id, cur_cname)
            ch_list = ", ".join(f"#{n} (<#{cid}>)" for cid, n in list(channel_names.items())[:40])
            cur_label = f"#{cur_cname} (<#{channel_id}>)" if cur_cname else f"<#{channel_id}>"
            ch_note = f"### Konteks channel saat ini\nKamu sedang berada di {cur_label}."
            if ch_list:
                ch_note += f"\nChannel teks di server ini: {ch_list}"
            extra_context = f"{extra_context}\n\n{ch_note}" if extra_context else ch_note

            for st in getattr(message.guild, "stickers", None) or []:
                guild_stickers.append({
                    "id": st.id,
                    "name": getattr(st, "name", ""),
                    "description": getattr(st, "description", "") or "",
                    "emoji": getattr(st, "emoji", "") or "",
                })
        if guild_stickers:
            sticker_names = ", ".join(s["name"] for s in guild_stickers[:30])
            sticker_note = f"### Stiker server yang tersedia\n{sticker_names}"
            extra_context = f"{extra_context}\n\n{sticker_note}" if extra_context else sticker_note

        messages = brain.build_messages(
            channel_id=channel_id,
            guild_id=guild_id,
            user_id=user_id,
            current_text=user_text,
            extra_context=extra_context,
            image_data_uris=image_data_uris,
        )

        loop = asyncio.get_running_loop()
        steps: asyncio.Queue = asyncio.Queue()
        status: dict = {"msg": None}
        pending_actions: list[dict] = []

        def on_step(reasoning, tool_calls):
            lines = []
            if reasoning:
                lines.append("💭 " + _short(reasoning, _STATUS_REASONING_CHARS))
            lines += [_describe_tool_call(c) for c in tool_calls]
            loop.call_soon_threadsafe(steps.put_nowait, ("step", lines))

        def on_delta(accumulated_text):
            loop.call_soon_threadsafe(steps.put_nowait, ("delta", accumulated_text))

        def resolve_image_url(img_channel_id, img_message_id, filename, fallback_url):
            fut = asyncio.run_coroutine_threadsafe(
                self._resolve_fresh_image_url(img_channel_id, img_message_id, filename, fallback_url),
                loop,
            )
            return fut.result(timeout=10)

        perms = getattr(message.author, "guild_permissions", None)
        caller_is_admin = (
            str(user_id) in {str(i) for i in config.ADMIN_IDS}
            or bool(perms and (perms.administrator or perms.manage_guild))
        )

        status_task = asyncio.create_task(self._run_status(message, steps, status))
        try:
            async with message.channel.typing():
                result = await asyncio.to_thread(
                    _generate_with_tools,
                    messages,
                    guild_id=guild_id,
                    caller_user_id=user_id,
                    channel_id=channel_id,
                    author=author,
                    on_step=on_step,
                    on_delta=on_delta,
                    pending_actions=pending_actions,
                    resolve_image_url=resolve_image_url,
                    guild_stickers=guild_stickers,
                    channel_names=channel_names,
                    is_admin=caller_is_admin,
                )
        finally:
            steps.put_nowait(None)
            await status_task

        if result is None and not pending_actions:
            apology = "Maaf, aku lagi nggak bisa jawab sekarang 😔"
            if not await self._edit_status(status["msg"], apology):
                await message.channel.send(apology)
            return

        if result:
            reply = chatbot._strip_name_prefix(result)
            await self._reply_chunked(message, reply, status=status["msg"])
            store.store_message(channel_id, "assistant", reply, guild_id=guild_id)
        elif status["msg"] is not None:
            try:
                await status["msg"].delete()
            except discord.HTTPException:
                pass

        await self._execute_pending_actions(message, pending_actions)

        # Learn durable facts in the background; never block the reply.
        asyncio.create_task(self._learn(user_id, guild_id, user_text, channel_id))

    async def _execute_pending_actions(self, message, actions: list[dict]) -> None:
        for act in actions:
            kind = act.get("type")
            try:
                if kind == "poll":
                    embed = poll.parse_poll({
                        "poll_question": act["question"],
                        "poll_choice": act["choices"],
                    })
                    poll_msg = await message.channel.send(embed=embed)
                    for choice in act["choices"]:
                        await poll_msg.add_reaction(choice["choice_emoji"])
                elif kind == "image" and act.get("bytes"):
                    fname = act.get("filename") or "generated.png"
                    file = discord.File(fp=io.BytesIO(act["bytes"]), filename=fname)
                    await message.channel.send(file=file)
                elif kind == "file" and act.get("bytes"):
                    fname = act.get("filename") or "output.txt"
                    file = discord.File(fp=io.BytesIO(act["bytes"]), filename=fname)
                    await message.channel.send(file=file)
                elif kind == "sticker" and act.get("sticker_id") is not None:
                    sid = act["sticker_id"]
                    sticker_obj = None
                    if message.guild is not None:
                        sticker_obj = next(
                            (s for s in (getattr(message.guild, "stickers", None) or []) if s.id == sid),
                            None,
                        )
                    if sticker_obj is None:
                        sticker_obj = self.bot.get_sticker(sid)
                    if sticker_obj is not None:
                        await message.channel.send(stickers=[sticker_obj])
                elif kind == "gif" and act.get("url"):
                    await message.channel.send(act["url"])
                elif kind == "delete_bot_messages":
                    await self._delete_own_messages(
                        message,
                        count=int(act.get("count") or 1),
                        target=str(act.get("target") or "auto"),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.error("Failed executing pending action %s: %s", kind, exc)

    async def _delete_own_messages(self, message, *, count: int = 1, target: str = "auto") -> int:
        """Delete the bot's own replied message or last ``count`` bot messages before ``message``."""
        bot_uid = getattr(getattr(self.bot, "user", None), "id", None)
        if bot_uid is None:
            return 0
        deleted = 0

        # 1. If user replied to one of the bot's own messages, delete that exact message.
        if target in ("auto", "replied") and getattr(message, "reference", None) and message.reference.message_id:
            ref_msg = getattr(message.reference, "resolved", None)
            if ref_msg is None:
                try:
                    ref_msg = await message.channel.fetch_message(message.reference.message_id)
                except Exception:  # noqa: BLE001
                    ref_msg = None
            if ref_msg is not None and getattr(getattr(ref_msg, "author", None), "id", None) == bot_uid:
                try:
                    await ref_msg.delete()
                    return 1
                except discord.HTTPException as exc:
                    logger.warning("Failed deleting replied bot message: %s", exc)
                    return 0
            if target == "replied":
                return 0

        # 2. Otherwise delete up to ``count`` recent bot messages sent before ``message``.
        limit = max(1, min(int(count), 5))
        async for hist_msg in message.channel.history(limit=30, before=message):
            if getattr(getattr(hist_msg, "author", None), "id", None) == bot_uid:
                try:
                    await hist_msg.delete()
                    deleted += 1
                except discord.HTTPException as exc:
                    logger.warning("Failed deleting bot message %s: %s", hist_msg.id, exc)
                if deleted >= limit:
                    break
        return deleted

    # ---- attachments (multi-attachment + direct vision) ----------------- #

    async def _handle_attachments(
        self,
        message,
        recorded_image_ids: list[tuple[object, int]],
        recorded_video_ids: list[tuple[object, int]] | None = None,
    ):
        """Process all supported attachments (up to ``_MAX_ATTACHMENTS``) on a message."""
        attachments = list(message.attachments)[:_MAX_ATTACHMENTS]
        id_by_att = {id(att): iid for att, iid in recorded_image_ids}
        vid_by_att = {id(att): vid for att, vid in (recorded_video_ids or [])}

        images = []
        videos = []
        audios = []
        docs = []
        for att in attachments:
            kind = media.classify_attachment(
                getattr(att, "filename", ""), getattr(att, "content_type", None)
            )
            if kind == "image":
                images.append(att)
            elif kind == "video":
                videos.append(att)
            elif kind == "audio":
                audios.append(att)
            elif kind == "document":
                docs.append(att)

        if images and "tandain" in str(message.content).lower():
            await generate_bounding_box.send_bounding_box(message)
            return

        if not images and not videos and not audios and not docs:
            await self._handle_chat(message)
            return

        image_descs: list[str] = []
        image_data_uris: list[str] = []
        extra_blocks: list[str] = []

        if images:
            if chatbot.DIRECT_VISION:
                for att in images:
                    try:
                        uri = await asyncio.to_thread(
                            chatbot.fetch_image_data_uri,
                            att.url,
                            getattr(att, "content_type", None),
                        )
                        image_data_uris.append(uri)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("Failed downloading image for direct vision: %s", e)
            else:
                prompt = str(message.content) or "Describe this image in detail"
                for idx, att in enumerate(images, start=1):
                    try:
                        desc = await asyncio.to_thread(
                            chatbot.get_image_description, att.url, prompt
                        )
                    except Exception as e:  # noqa: BLE001
                        await message.channel.send(f"Gagal baca gambar: {e}")
                        return
                    iid = id_by_att.get(id(att))
                    if iid is not None and desc:
                        store.update_image_description(iid, desc)
                    if desc:
                        if len(images) > 1:
                            fname = getattr(att, "filename", f"gambar-{idx}")
                            image_descs.append(f"[Gambar {idx}: {fname}]\n{desc}")
                        else:
                            image_descs.append(desc)

        for att in videos[:2]:
            fname = getattr(att, "filename", "video.mp4")
            att_size = getattr(att, "size", None)
            max_b = video._max_video_bytes()
            if isinstance(att_size, int) and att_size > max_b:
                extra_blocks.append(
                    f"### Video dari pengguna ({fname})\n"
                    f"Ukuran file ({att_size / (1024 * 1024):.1f} MB) melebihi batas {max_b // (1024 * 1024)} MB."
                )
                continue
            try:
                async with message.channel.typing():
                    raw = await att.read()
                    vid = vid_by_att.get(id(att))
                    analysis = await asyncio.to_thread(
                        video.analyze_video,
                        raw,
                        question=str(message.content) or None,
                        filename=fname,
                        cache_key=f"vid-{vid}" if vid is not None else None,
                    )
                if vid is not None and analysis:
                    store.update_video_description(vid, analysis[:1500])
                extra_blocks.append(f"### Analisis video yang dikirim pengguna ({fname})\n{analysis}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed analyzing Discord video %s: %s", fname, exc)
                await message.channel.send(f"Gagal menganalisis video: {exc}")
                return

        for att in audios:
            try:
                raw = await att.read()
                transcript = await asyncio.to_thread(
                    media.transcribe_audio, raw, getattr(att, "filename", "voice.ogg")
                )
            except Exception as exc:  # noqa: BLE001
                await message.channel.send(f"Gagal memproses audio: {exc}")
                return
            if not transcript:
                await message.channel.send("Maaf, aku gagal mentranskrip pesan suara tersebut 😔")
                return
            extra_blocks.append(f"### Transkrip pesan suara pengguna ({att.filename})\n{transcript}")

        for att in docs:
            try:
                raw = await att.read()
                doc_text = await asyncio.to_thread(
                    media.extract_document_text, raw, getattr(att, "filename", "file.txt")
                )
            except Exception as exc:  # noqa: BLE001
                await message.channel.send(f"Gagal membaca dokumen: {exc}")
                return
            if not doc_text:
                await message.channel.send("Maaf, isi dokumen ini tidak bisa diekstrak 😔")
                return
            extra_blocks.append(f"### Isi dokumen yang dikirim pengguna ({att.filename})\n{doc_text}")

        await self._handle_chat(
            message,
            image_context="\n\n".join(image_descs) if image_descs else None,
            attachment_context="\n\n".join(extra_blocks) if extra_blocks else None,
            image_data_uris=image_data_uris or None,
        )

    async def _handle_audio(self, message, attachment):
        try:
            raw = await attachment.read()
            transcript = await asyncio.to_thread(
                media.transcribe_audio, raw, getattr(attachment, "filename", "voice.ogg")
            )
        except Exception as exc:  # noqa: BLE001
            await message.channel.send(f"Gagal memproses audio: {exc}")
            return
        if not transcript:
            await message.channel.send("Maaf, aku gagal mentranskrip pesan suara tersebut 😔")
            return
        ctx = f"### Transkrip pesan suara pengguna ({attachment.filename})\n{transcript}"
        await self._handle_chat(message, attachment_context=ctx)

    async def _handle_document(self, message, attachment):
        try:
            raw = await attachment.read()
            doc_text = await asyncio.to_thread(
                media.extract_document_text, raw, getattr(attachment, "filename", "file.txt")
            )
        except Exception as exc:  # noqa: BLE001
            await message.channel.send(f"Gagal membaca dokumen: {exc}")
            return
        if not doc_text:
            await message.channel.send("Maaf, isi dokumen ini tidak bisa diekstrak 😔")
            return
        ctx = f"### Isi dokumen yang dikirim pengguna ({attachment.filename})\n{doc_text}"
        await self._handle_chat(message, attachment_context=ctx)

    # ---- /tldr ---------------------------------------------------------- #

    @app_commands.command(name="tldr", description="Ringkas obrolan terakhir di channel ini.")
    @app_commands.describe(
        count="Jumlah pesan terakhir yang diringkas (default 50, maks 200).",
        hours="Opsional: batasi ke N jam terakhir.",
    )
    async def tldr(
        self,
        interaction: discord.Interaction,
        count: app_commands.Range[int, 5, 200] = 50,
        hours: float | None = None,
    ):
        await interaction.response.defer(thinking=True)
        summary = await asyncio.to_thread(
            brain.summarize_catchup,
            str(interaction.channel_id),
            limit=count,
            hours=hours,
        )
        if not summary:
            await interaction.followup.send("Belum ada obrolan yang cukup untuk diringkas di channel ini.")
            return
        parts = chunk_text(f"**📋 TL;DR Channel**\n{summary}")
        await interaction.followup.send(parts[0])
        for part in parts[1:]:
            await interaction.channel.send(part)

    async def _resolve_fresh_image_url(self, channel_id, message_id, filename, fallback_url) -> str:
        """Fetch the original Discord message to obtain a fresh, non-expired CDN URL."""
        try:
            cid = int(channel_id)
            mid = int(message_id)
            ch = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
            orig = await ch.fetch_message(mid)
            attachments = getattr(orig, "attachments", None) or []
            if filename:
                for att in attachments:
                    if getattr(att, "filename", None) == filename and getattr(att, "url", None):
                        return att.url
            for att in attachments:
                if getattr(att, "url", None):
                    return att.url
        except Exception as exc:  # noqa: BLE001
            logger.info("Could not refresh Discord image URL (ch=%s msg=%s): %s", channel_id, message_id, exc)
        return fallback_url

    async def _handle_image(self, message, *, image_id: int | None = None):
        """Image path. ``tandain`` → bounding box (no memory). Otherwise build a
        vision description and route it through persona + memory (#7)."""
        if "tandain" in str(message.content).lower():
            await generate_bounding_box.send_bounding_box(message)
            return

        try:
            desc = await asyncio.to_thread(
                chatbot.get_image_description,
                message.attachments[0].url,
                str(message.content) or "Describe this image in detail",
            )
        except Exception as e:  # noqa: BLE001
            await message.channel.send(f"Gagal baca gambar: {e}")
            return

        if image_id is not None and desc:
            store.update_image_description(image_id, desc)

        await self._handle_chat(message, image_context=desc)

    async def _send_reply(self, message, text):
        """Reply without pinging; if the original was deleted, send plainly."""
        try:
            return await message.reply(text, mention_author=False)
        except discord.HTTPException as e:
            logger.warning("reply failed (%s), falling back to channel.send", e)
            return await message.channel.send(text)

    async def _run_status(self, message, steps, status):
        """Consume tool-step and streaming-delta events until ``None``; post on
        first event and throttle streaming edits to ``_STREAM_EDIT_INTERVAL``."""
        lines: list[str] = []
        last_edit = 0.0
        last_rendered = ""
        while True:
            item = await steps.get()
            if item is None:
                return
            if isinstance(item, tuple) and len(item) == 2:
                kind, payload = item
            else:
                kind, payload = "step", item

            if kind == "step":
                lines.extend(payload)
                text = _status_text(lines)
                force = True
            elif kind == "delta":
                preview = chatbot._strip_name_prefix(payload)
                if not preview or len(preview) < 12:
                    continue
                text = (preview[: _CHUNK_WIDTH - 2] + " ▌") if len(preview) > _CHUNK_WIDTH - 2 else (preview + " ▌")
                force = False
            else:
                continue

            now = time.monotonic()
            if not force and (now - last_edit) < _STREAM_EDIT_INTERVAL:
                continue
            if text == last_rendered:
                continue

            try:
                if status["msg"] is None:
                    status["msg"] = await self._send_reply(message, text)
                else:
                    await status["msg"].edit(content=text)
                last_edit = now
                last_rendered = text
            except discord.HTTPException as e:
                logger.info("status update failed: %s", e)

    async def _edit_status(self, status_msg, text) -> bool:
        """Turn the status message into ``text``. False if there is none or it failed."""
        if status_msg is None:
            return False
        try:
            await status_msg.edit(content=text)
            return True
        except discord.HTTPException as e:
            logger.info("status edit failed (%s); sending a new message", e)
            return False

    async def _reply_chunked(self, message, text, *, status=None):
        """First chunk replaces the status message if there is one, else goes
        via ``message.reply`` (no author ping); the rest via send (#2)."""
        parts = chunk_text(text)
        first, *rest = parts
        if not await self._edit_status(status, first):
            await self._send_reply(message, first)
        for part in rest:
            await message.channel.send(part)

    async def _learn(self, user_id, guild_id, user_text, channel_id):
        try:
            await asyncio.to_thread(
                brain.extract_facts, user_id, guild_id, user_text, channel_id=channel_id
            )
            await asyncio.to_thread(brain.maybe_compact, channel_id)
        except Exception as e:  # noqa: BLE001
            logger.error("Background learn failed: %s", e)

    async def _passive_learn(self, user_id, guild_id, user_text, channel_id):
        try:
            if PASSIVE_FACT_EXTRACTION:
                await asyncio.to_thread(
                    brain.extract_facts, user_id, guild_id, user_text, channel_id=channel_id
                )
            if store.unsummarized_count(channel_id) >= config.SUMMARY_THRESHOLD:
                await asyncio.to_thread(brain.maybe_compact, channel_id)
        except Exception as e:  # noqa: BLE001
            logger.error("Passive learn failed: %s", e)


def _trace():
    import traceback
    return traceback.format_exc()


async def setup(bot):
    await bot.add_cog(ChatCog(bot))
