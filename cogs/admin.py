"""AdminCog: persona, channel mode, custom nicknames, feedback inbox, stats, and owner-only sync.

Commands:
- ``/persona set|show|reset``        — manage guild persona (admin)
- ``/channel mode|status``           — set channel mode normal/active/muted (admin)
- ``/nickname set|show|reset``       — per-guild trigger nicknames (admin)
- ``/feedback list|clear``           — view/clear feedback.json inbox (admin)
- ``/stats``                         — bot health, DB counts, and tool metrics
- ``!sync``                          — owner-only prefix command to sync app commands
"""

import discord
from discord import app_commands
from discord.ext import commands

from cogs import chat
from memory import store
from services.chatbot import brain, llm
from utils import config, metrics
from utils.logger import logger


def _is_privileged(interaction: discord.Interaction) -> bool:
    """True if the invoker may manage admin settings: config ADMIN_IDS, or has
    manage_guild / administrator in this guild."""
    if str(interaction.user.id) in {str(i) for i in config.ADMIN_IDS}:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and (perms.administrator or perms.manage_guild))


def _fmt_uptime(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


class AdminCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    persona = app_commands.Group(
        name="persona", description="Kelola persona bot untuk server ini."
    )
    channel = app_commands.Group(
        name="channel", description="Atur mode respons bot di channel ini."
    )
    nickname = app_commands.Group(
        name="nickname", description="Atur nama panggilan pemicu bot di server ini."
    )
    feedback = app_commands.Group(
        name="feedback", description="Kelola kotak masuk feedback pengguna."
    )
    model = app_commands.Group(
        name="model", description="Lihat atau ganti model LLM aktif (persisten)."
    )

    # ---- /persona ------------------------------------------------------- #

    @persona.command(name="set", description="Setel persona khusus untuk server ini.")
    @app_commands.describe(text="Teks system prompt persona yang baru.")
    async def persona_set(self, interaction: discord.Interaction, text: str):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message(
                "Persona hanya bisa disetel di dalam server.", ephemeral=True
            )
            return
        text = text.strip()
        if not text:
            await interaction.response.send_message(
                "Teks persona tidak boleh kosong.", ephemeral=True
            )
            return
        store.set_persona(str(interaction.guild.id), text, updated_by=interaction.user.id)
        await interaction.response.send_message(
            "Persona untuk server ini sudah diperbarui ✨", ephemeral=True
        )

    @persona.command(name="show", description="Tampilkan persona yang aktif.")
    async def persona_show(self, interaction: discord.Interaction):
        guild_id = str(interaction.guild.id) if interaction.guild else None
        active = brain.resolve_persona(guild_id)
        await interaction.response.send_message(active[:1990], ephemeral=True)

    @persona.command(name="reset", description="Kembalikan persona ke default.")
    async def persona_reset(self, interaction: discord.Interaction):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message(
                "Persona hanya bisa diatur di dalam server.", ephemeral=True
            )
            return
        removed = store.clear_persona(str(interaction.guild.id))
        await interaction.response.send_message(
            "Persona dikembalikan ke default 🎀" if removed else "Belum ada persona khusus.",
            ephemeral=True,
        )

    # ---- /channel ------------------------------------------------------- #

    @channel.command(name="mode", description="Setel mode respons di channel ini (admin).")
    @app_commands.choices(mode=[
        app_commands.Choice(name="normal (butuh panggilan/mention/reply)", value="normal"),
        app_commands.Choice(name="active (auto-reply semua pesan)", value="active"),
        app_commands.Choice(name="muted (diam di channel ini)", value="muted"),
    ])
    async def channel_mode(self, interaction: discord.Interaction, mode: app_commands.Choice[str]):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        store.set_channel_mode(str(interaction.channel_id), mode.value, updated_by=interaction.user.id)
        await interaction.response.send_message(
            f"Mode channel ini diubah ke **{mode.value}** ✅", ephemeral=True
        )

    @channel.command(name="triggers", description="Pilih cara memanggil bot di channel ini (admin).")
    @app_commands.choices(triggers=[
        app_commands.Choice(name="all (mention + reply + regex)", value="mention,reply,regex"),
        app_commands.Choice(name="mention + reply (tanpa regex nama)", value="mention,reply"),
        app_commands.Choice(name="mention only (@mention saja)", value="mention"),
        app_commands.Choice(name="reply only (balas pesan bot saja)", value="reply"),
        app_commands.Choice(name="regex only (panggilan nama saja)", value="regex"),
        app_commands.Choice(name="regex + reply (tanpa @mention)", value="regex,reply"),
        app_commands.Choice(name="regex + mention (tanpa reply)", value="regex,mention"),
    ])
    async def channel_triggers(self, interaction: discord.Interaction, triggers: app_commands.Choice[str]):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        selected = [t.strip() for t in triggers.value.split(",") if t.strip()]
        saved = store.set_channel_triggers(
            str(interaction.channel_id), selected, updated_by=interaction.user.id
        )
        await interaction.response.send_message(
            f"Pemicu panggilan channel ini diubah ke: {', '.join(f'`{t}`' for t in saved)} ✅",
            ephemeral=True,
        )

    @channel.command(name="status", description="Lihat mode respons & pemicu yang aktif di channel ini.")
    async def channel_status(self, interaction: discord.Interaction):
        mode = store.get_channel_mode(str(interaction.channel_id))
        trigs = sorted(store.get_channel_triggers(str(interaction.channel_id)))
        await interaction.response.send_message(
            f"Mode channel saat ini: **{mode}**\n"
            f"Pemicu panggilan aktif: {', '.join(f'`{t}`' for t in trigs)}",
            ephemeral=True,
        )

    # ---- /nickname ------------------------------------------------------ #

    @nickname.command(name="set", description="Setel daftar nama panggilan pemicu (dipisah koma).")
    @app_commands.describe(names="Daftar nama dipisah koma, mis. 'mei, unmei, bestie'.")
    async def nickname_set(self, interaction: discord.Interaction, names: str):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message(
                "Nickname khusus hanya bisa disetel di dalam server.", ephemeral=True
            )
            return
        parts = [p.strip() for p in names.split(",") if p.strip()]
        if not parts:
            await interaction.response.send_message("Berikan minimal satu nama panggilan.", ephemeral=True)
            return
        saved = store.set_nicknames(str(interaction.guild.id), parts, updated_by=interaction.user.id)
        await interaction.response.send_message(
            f"Nama panggilan server ini diperbarui: {', '.join(f'`{n}`' for n in saved)} ✨",
            ephemeral=True,
        )

    @nickname.command(name="show", description="Lihat nama panggilan pemicu yang aktif.")
    async def nickname_show(self, interaction: discord.Interaction):
        gid = str(interaction.guild.id) if interaction.guild else None
        custom = store.get_nicknames(gid) if gid else None
        active = custom or config.NICKNAME_LIST
        tag = "(khusus server)" if custom else "(default)"
        await interaction.response.send_message(
            f"Nama panggilan aktif {tag}: {', '.join(f'`{n}`' for n in active)}",
            ephemeral=True,
        )

    @nickname.command(name="reset", description="Kembalikan nama panggilan pemicu ke default.")
    async def nickname_reset(self, interaction: discord.Interaction):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message("Hanya bisa diatur di dalam server.", ephemeral=True)
            return
        removed = store.clear_nicknames(str(interaction.guild.id))
        await interaction.response.send_message(
            "Nama panggilan dikembalikan ke default 🎀" if removed else "Belum ada nama panggilan khusus.",
            ephemeral=True,
        )

    # ---- /feedback ------------------------------------------------------ #

    @feedback.command(name="list", description="Lihat daftar feedback pengguna yang tercatat (admin).")
    async def feedback_list(self, interaction: discord.Interaction):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        items = chat.read_feedback()
        if not items:
            await interaction.response.send_message("Kotak masuk feedback kosong.", ephemeral=True)
            return
        lines = []
        for idx, item in enumerate(items, start=1):
            cat = item.get("category", "feature")
            author = item.get("author") or item.get("user_id") or "?"
            sugg = item.get("suggestion", "")
            lines.append(f"`#{idx}` [{cat}] **{author}**: {sugg}")
        await interaction.response.send_message(
            ("📝 **Feedback Inbox:**\n" + "\n".join(lines))[:1990], ephemeral=True
        )

    @feedback.command(name="clear", description="Hapus satu atau semua feedback yang tercatat (admin).")
    @app_commands.describe(index="Nomor feedback (1-based) yang dihapus. Kosongkan untuk hapus semua.")
    async def feedback_clear(self, interaction: discord.Interaction, index: int | None = None):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        removed = chat.clear_feedback(index=index)
        await interaction.response.send_message(
            f"Menghapus {removed} entri feedback 🗑️" if removed else "Tidak ada entri feedback yang dihapus.",
            ephemeral=True,
        )

    # ---- /model --------------------------------------------------------- #

    @model.command(name="show", description="Lihat model LLM yang sedang aktif.")
    async def model_show(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            f"🤖 Model aktif: `{llm.get_model()}` (fast: `{llm.FAST_MODEL}`)",
            ephemeral=True,
        )

    @model.command(name="set", description="Ganti model LLM aktif (disimpan lintas restart).")
    @app_commands.describe(model_id="ID model OpenAI-compatible (mis. openai/gpt-4o-mini).")
    async def model_set(self, interaction: discord.Interaction, model_id: str):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        cleaned = model_id.strip()
        if not cleaned:
            await interaction.response.send_message("ID model tidak boleh kosong.", ephemeral=True)
            return
        llm.set_model(cleaned)
        await interaction.response.send_message(
            f"✅ Model aktif diubah ke `{cleaned}` (tersimpan permanen).",
            ephemeral=True,
        )

    @model.command(name="reset", description="Kembalikan model LLM ke default .env.")
    async def model_reset(self, interaction: discord.Interaction):
        if not _is_privileged(interaction):
            await interaction.response.send_message(
                "Perintah ini hanya untuk admin server 🔒", ephemeral=True
            )
            return
        default_model = llm.reset_model()
        await interaction.response.send_message(
            f"🔄 Model dikembalikan ke default: `{default_model}`.",
            ephemeral=True,
        )

    # ---- /stats --------------------------------------------------------- #

    @app_commands.command(name="stats", description="Lihat status kesehatan bot, memori DB, dan pemakaian tool.")
    async def stats(self, interaction: discord.Interaction):
        db = store.get_stats()
        rt = metrics.snapshot()
        llm_m = rt.get("llm") or {}
        size_kb = db["db_bytes"] / 1024.0
        size_str = f"{size_kb / 1024:.2f} MB" if size_kb >= 1024 else f"{size_kb:.1f} KB"
        tools_summary = ", ".join(
            f"`{k}`: {v}" for k, v in sorted(rt["tools"].items(), key=lambda kv: -kv[1])
        ) or "belum ada"
        lines = [
            f"📊 **Status {config.BOT_NAME}**",
            f"• Model aktif: `{llm.get_model()}` (fast: `{llm.FAST_MODEL}`)",
            f"• Uptime: `{_fmt_uptime(rt['uptime_seconds'])}`",
            f"• DB size: `{size_str}`",
            f"• Pesan tersimpan: `{db['messages']}` | Ringkasan channel: `{db['summaries']}`",
            f"• Fakta aktif: `{db['facts_live']}` | Pengingat aktif: `{db['reminders_active']}`",
            f"• Briefing terjadwal: `{db['briefings']}` | Ulang tahun: `{db['birthdays']}`",
            f"• LLM calls: `{llm_m.get('calls', 0)}` (err: `{llm_m.get('errors', 0)}`) | avg: `{llm_m.get('avg_latency_ms', 0)} ms` | tokens: `{llm_m.get('prompt_tokens', 0)}in/{llm_m.get('completion_tokens', 0)}out`",
            f"• Pemakaian tool: {tools_summary}",
        ]
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    # ---- !sync (owner-only) -------------------------------------------- #

    @commands.command(name="sync")
    @commands.is_owner()
    async def sync(self, ctx: commands.Context):
        """Sync the application-command tree. Owner only."""
        try:
            synced = await self.bot.tree.sync()
            await ctx.send(f"Synced {len(synced)} command(s). 🔄")
        except Exception as e:  # noqa: BLE001
            logger.error("Tree sync failed: %s", e)
            await ctx.send(f"Sync gagal: {e}")

    @sync.error
    async def sync_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.NotOwner):
            await ctx.send("Perintah ini hanya untuk pemilik bot 🔒")
        else:
            logger.error("!sync error: %s", error)


async def setup(bot):
    await bot.add_cog(AdminCog(bot))
