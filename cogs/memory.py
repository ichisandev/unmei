"""MemoryCog: user-facing memory controls, server lore, memory export, and retention cron.

Commands:
- ``/forget [user]``          — drop stored facts about a user (admin-gated)
- ``/remember <text>``        — store an explicit fact about the caller
- ``/memory optout``          — opt out of memory/fact-extraction
- ``/memory optin``           — opt back in
- ``/memory show``            — list the caller's own stored facts
- ``/memory delete <fact_id>``— delete a single stored fact of the caller by ID
- ``/memory export``          — download a JSON export of the caller's memory
- ``/lore add|list|delete``   — manage shared server lore facts
"""

import asyncio
import io
import json

import discord
from discord import app_commands
from discord.ext import commands, tasks

from utils import config
from utils.logger import logger
from memory import store
from services.chatbot import embeddings


def _is_privileged(interaction: discord.Interaction) -> bool:
    if str(interaction.user.id) in {str(i) for i in config.ADMIN_IDS}:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and (perms.administrator or perms.manage_guild))


# --------------------------------------------------------------------------- #
# Pure helper (unit-tested)
# --------------------------------------------------------------------------- #

def parse_remember(text):
    """Parse ``/remember`` input into ``(predicate, object)``.

    - ``"likes: sushi"`` → ``("likes", "sushi")`` (first colon splits).
    - Free text ``"suka main gitar"`` → ``("note", "suka main gitar")``.

    Returns ``None`` if there's no usable content after trimming.
    Pure and deterministic.
    """
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None

    if ":" in text:
        predicate, _, obj = text.partition(":")
        predicate = predicate.strip()
        obj = obj.strip()
        if predicate and obj:
            return (predicate, obj)
        # Colon present but one side empty → treat the whole thing as a note.
        return ("note", text.replace(":", " ").strip() or text)

    return ("note", text)


class MemoryCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    memory = app_commands.Group(
        name="memory", description="Kelola memori bot tentang kamu."
    )
    lore = app_commands.Group(
        name="lore", description="Kelola fakta/lore bersama untuk server ini."
    )

    async def cog_load(self) -> None:
        if not self.retention_prune.is_running():
            self.retention_prune.start()

    async def cog_unload(self) -> None:
        if self.retention_prune.is_running():
            self.retention_prune.cancel()

    @tasks.loop(hours=24)
    async def retention_prune(self) -> None:
        try:
            await asyncio.to_thread(store.prune_messages)
        except Exception as exc:  # noqa: BLE001
            logger.error("Retention prune failed: %s", exc)
        try:
            await asyncio.to_thread(store.backup_db)
        except Exception as exc:  # noqa: BLE001
            logger.error("Daily SQLite backup failed: %s", exc)
        if embeddings.is_enabled():
            try:
                await asyncio.to_thread(embeddings.backfill_missing_embeddings)
            except Exception as exc:  # noqa: BLE001
                logger.error("Embedding backfill failed: %s", exc)

    @retention_prune.before_loop
    async def before_retention_prune(self) -> None:
        await self.bot.wait_until_ready()

    # ---- /forget -------------------------------------------------------- #

    @app_commands.command(name="forget", description="Lupakan fakta tentang seorang pengguna (admin).")
    @app_commands.describe(user="Pengguna yang faktanya akan dilupakan (default: kamu sendiri).")
    async def forget(self, interaction: discord.Interaction, user: discord.User | None = None):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        target = user.id if user else interaction.user.id
        n = store.forget_subject(f"user:{target}")
        await interaction.response.send_message(f"Melupakan {n} fakta 🗑️", ephemeral=True)

    # ---- /remember ------------------------------------------------------ #

    @app_commands.command(name="remember", description="Simpan fakta tentang dirimu.")
    @app_commands.describe(text="'predikat: objek' (mis. 'suka: sushi') atau teks bebas.")
    async def remember(self, interaction: discord.Interaction, text: str):
        parsed = parse_remember(text)
        if parsed is None:
            await interaction.response.send_message(
                "Kasih aku sesuatu untuk diingat ya 🙏", ephemeral=True
            )
            return
        predicate, obj = parsed
        guild_id = str(interaction.guild.id) if interaction.guild else None
        fact_id = store.remember(
            f"user:{interaction.user.id}", predicate, obj, guild_id=guild_id
        )
        if embeddings.is_enabled():
            asyncio.create_task(asyncio.to_thread(embeddings.embed_fact_if_enabled, fact_id, predicate, obj))
        await interaction.response.send_message(
            f"Oke, aku ingat: **{predicate}** → {obj} 📝", ephemeral=True
        )

    # ---- /memory optout ------------------------------------------------- #

    @memory.command(name="optout", description="Berhenti dari penyimpanan memori/fakta.")
    async def optout(self, interaction: discord.Interaction):
        store.set_optout(str(interaction.user.id), True)
        await interaction.response.send_message(
            "Oke, aku berhenti menyimpan fakta tentang kamu 🤐", ephemeral=True
        )

    # ---- /memory optin -------------------------------------------------- #

    @memory.command(name="optin", description="Aktifkan lagi penyimpanan memori/fakta.")
    async def optin(self, interaction: discord.Interaction):
        store.set_optout(str(interaction.user.id), False)
        await interaction.response.send_message(
            "Siap, aku akan mengingat lagi tentang kamu ✨", ephemeral=True
        )

    # ---- /memory show --------------------------------------------------- #

    def _fact_scope_label(self, guild_id: str | None) -> str:
        if guild_id is None:
            return "DM"
        try:
            guild = self.bot.get_guild(int(guild_id))
        except (TypeError, ValueError):
            guild = None
        return guild.name if guild is not None else "server"

    @memory.command(name="show", description="Lihat fakta yang aku ingat tentang kamu.")
    async def show(self, interaction: discord.Interaction):
        facts = store.facts_for(f"user:{interaction.user.id}")
        if not facts:
            await interaction.response.send_message(
                "Aku belum menyimpan fakta apa pun tentang kamu.", ephemeral=True
            )
            return
        lines = [
            f"• [#{f['id']}] {f['predicate']}: {f['object']} ({self._fact_scope_label(f.get('guild_id'))})"
            for f in facts
        ]
        body = "Yang aku ingat tentang kamu:\n" + "\n".join(lines)
        await interaction.response.send_message(body[:1990], ephemeral=True)

    # ---- /memory delete ------------------------------------------------- #

    @memory.command(name="delete", description="Hapus satu fakta tentang kamu berdasarkan ID.")
    @app_commands.describe(fact_id="ID fakta yang ingin dihapus (lihat lewat /memory show).")
    async def delete(self, interaction: discord.Interaction, fact_id: int):
        deleted = store.delete_fact(fact_id, f"user:{interaction.user.id}")
        if deleted:
            await interaction.response.send_message(
                f"Fakta `[#{fact_id}]` sudah dihapus 🗑️", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"Fakta `[#{fact_id}]` tidak ditemukan atau bukan milikmu.", ephemeral=True
            )

    # ---- /memory export ------------------------------------------------- #

    @memory.command(name="export", description="Unduh salinan JSON memori milikmu.")
    async def export(self, interaction: discord.Interaction):
        payload = store.export_user_memory(str(interaction.user.id))
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        file = discord.File(fp=io.BytesIO(raw), filename=f"memory_{interaction.user.id}.json")
        await interaction.response.send_message(
            "Ini salinan data memorimu 📦", file=file, ephemeral=True
        )

    # ---- /lore ---------------------------------------------------------- #

    @lore.command(name="add", description="Tambahkan fakta/lore bersama untuk server ini.")
    @app_commands.describe(text="'topik: isi' atau teks bebas (mis. 'inside_joke: Kopi jam 2 pagi').")
    async def lore_add(self, interaction: discord.Interaction, text: str):
        if interaction.guild is None:
            await interaction.response.send_message("Lore hanya bisa digunakan di dalam server.", ephemeral=True)
            return
        parsed = parse_remember(text)
        if parsed is None:
            await interaction.response.send_message("Isi lore tidak boleh kosong.", ephemeral=True)
            return
        predicate, obj = parsed
        gid = str(interaction.guild.id)
        fact_id = store.remember(f"guild:{gid}", predicate, obj, guild_id=gid)
        if embeddings.is_enabled():
            asyncio.create_task(asyncio.to_thread(embeddings.embed_fact_if_enabled, fact_id, predicate, obj))
        await interaction.response.send_message(
            f"Lore server dicatat (`[#{fact_id}]`): **{predicate}** → {obj} 📖", ephemeral=True
        )

    @lore.command(name="list", description="Lihat daftar lore server ini.")
    async def lore_list(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Lore hanya bisa digunakan di dalam server.", ephemeral=True)
            return
        gid = str(interaction.guild.id)
        facts = store.facts_for(f"guild:{gid}", limit=50)
        if not facts:
            await interaction.response.send_message("Belum ada lore yang tercatat di server ini.", ephemeral=True)
            return
        lines = [f"• `[#{f['id']}]` **{f['predicate']}**: {f['object']}" for f in facts]
        await interaction.response.send_message(("📖 Lore server ini:\n" + "\n".join(lines))[:1990], ephemeral=True)

    @lore.command(name="delete", description="Hapus satu lore server berdasarkan ID (admin).")
    @app_commands.describe(fact_id="ID lore yang ingin dihapus (lihat lewat /lore list).")
    async def lore_delete(self, interaction: discord.Interaction, fact_id: int):
        if interaction.guild is None:
            await interaction.response.send_message("Lore hanya bisa digunakan di dalam server.", ephemeral=True)
            return
        if not _is_privileged(interaction):
            await interaction.response.send_message("Perintah ini hanya untuk admin server 🔒", ephemeral=True)
            return
        gid = str(interaction.guild.id)
        deleted = store.delete_fact(fact_id, f"guild:{gid}")
        await interaction.response.send_message(
            f"Lore `[#{fact_id}]` sudah dihapus 🗑️" if deleted else f"Lore `[#{fact_id}]` tidak ditemukan.",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(MemoryCog(bot))
