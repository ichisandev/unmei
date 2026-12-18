"""RemindersCog: scheduled reminders (one-shot & recurring), timezones, daily briefings, and birthdays.

Commands:
- ``/reminders``                          — list pending reminders (ephemeral)
- ``/reminder_cancel <reminder_id>``      — cancel one of the caller's reminders (ephemeral)
- ``/timezone [tz]``                      — show or set preferred timezone (ephemeral)
- ``/briefing add|list|remove``           — manage scheduled daily channel briefings (admin)
- ``/birthday set|list|remove``           — track & wish server birthdays
"""

import asyncio
from datetime import datetime, timezone
import io
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from cogs.chat import chunk_text
from memory import store
from services.chatbot import brain, scheduler, tools, utilities, websearch
from services.embed_component import poll
from utils import config
from utils.logger import logger


def _is_privileged(interaction: discord.Interaction) -> bool:
    if str(interaction.user.id) in {str(i) for i in config.ADMIN_IDS}:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and (perms.administrator or perms.manage_guild))


class RemindersCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    briefing = app_commands.Group(
        name="briefing", description="Kelola briefing harian terjadwal di channel ini."
    )
    birthday = app_commands.Group(
        name="birthday", description="Catat dan rayakan ulang tahun anggota server."
    )
    tasks_group = app_commands.Group(
        name="tasks", description="Kelola tugas agentic terjadwal milikmu."
    )

    async def cog_load(self) -> None:
        if not self.check_reminders.is_running():
            self.check_reminders.start()
        if not self.check_schedules.is_running():
            self.check_schedules.start()

    async def cog_unload(self) -> None:
        if self.check_reminders.is_running():
            self.check_reminders.cancel()
        if self.check_schedules.is_running():
            self.check_schedules.cancel()

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        if not self.check_reminders.is_running():
            self.check_reminders.start()
        if not self.check_schedules.is_running():
            self.check_schedules.start()

    # ---- Background loops ----------------------------------------------- #

    @tasks.loop(seconds=30)
    async def check_reminders(self) -> None:
        try:
            due = store.due_reminders()
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to query due reminders: %s", exc)
            return

        for r in due:
            try:
                cid = int(r["channel_id"])
                channel = self.bot.get_channel(cid)
                if channel is None:
                    channel = await self.bot.fetch_channel(cid)
                rec = r.get("recurrence")
                rec_badge = f" (🔁 {rec})" if rec else ""
                await channel.send(f"⏰ <@{r['user_id']}> Pengingat{rec_badge}: {r['text']}")
                store.complete_reminder(r["id"])
            except (discord.NotFound, discord.Forbidden) as exc:
                # Channel is gone or inaccessible; mark sent so we don't retry forever.
                logger.warning("Cannot deliver reminder %s to channel %s: %s", r["id"], r["channel_id"], exc)
                try:
                    store.mark_reminder_sent(r["id"])
                except Exception as mark_exc:  # noqa: BLE001
                    logger.error("Failed to mark undeliverable reminder %s sent: %s", r["id"], mark_exc)
            except Exception as exc:  # noqa: BLE001
                logger.error("Error delivering reminder %s: %s", r["id"], exc)

    @check_reminders.before_loop
    async def before_check_reminders(self) -> None:
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=60)
    async def check_schedules(self) -> None:
        # 1. Daily briefings
        try:
            due_b = store.due_briefings()
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to query due briefings: %s", exc)
            due_b = []

        for b in due_b:
            try:
                cid = int(b["channel_id"])
                channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
                results = await asyncio.to_thread(websearch.search, b["topic"])
                post = await asyncio.to_thread(brain.generate_briefing, b["topic"], results)
                if post:
                    await channel.send(f"📰 **Briefing Harian — {b['topic']}**\n{post[:1900]}")
                store.mark_briefing_ran(b["id"], b["run_date"])
            except (discord.NotFound, discord.Forbidden) as exc:
                logger.warning("Briefing %s channel inaccessible: %s", b["id"], exc)
                store.mark_briefing_ran(b["id"], b["run_date"])
            except Exception as exc:  # noqa: BLE001
                logger.error("Error running briefing %s: %s", b["id"], exc)

        # 2. Birthdays (checked in Asia/Jakarta)
        try:
            now_local = datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Jakarta"))
            due_bd = store.due_birthdays(now_local.month, now_local.day, now_local.year)
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to query due birthdays: %s", exc)
            due_bd = []

        for bd in due_bd:
            if not bd.get("channel_id"):
                continue
            try:
                cid = int(bd["channel_id"])
                channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
                name_part = f" ({bd['label']})" if bd.get("label") else ""
                await channel.send(
                    f"🎂 Selamat ulang tahun <@{bd['user_id']}>{name_part}! "
                    "Semoga panjang umur, sehat selalu, dan semua harapannya tercapai! 🎉"
                )
                store.mark_birthday_wished(bd["guild_id"], bd["user_id"], now_local.year)
            except (discord.NotFound, discord.Forbidden) as exc:
                logger.warning("Birthday channel inaccessible for user %s: %s", bd["user_id"], exc)
                store.mark_birthday_wished(bd["guild_id"], bd["user_id"], now_local.year)
            except Exception as exc:  # noqa: BLE001
                logger.error("Error sending birthday wish for %s: %s", bd["user_id"], exc)

        # 3. Scheduled agentic tasks
        try:
            due_tasks = store.due_scheduled_tasks()
        except Exception as exc:  # noqa: BLE001
            logger.error("Failed to query due scheduled tasks: %s", exc)
            due_tasks = []

        for t in due_tasks:
            await self._deliver_scheduled_task(t)

    async def _deliver_scheduled_task(self, t: dict, *, advance_schedule: bool = True) -> bool:
        """Execute and deliver one scheduled agentic task to its target channel."""
        try:
            cid = int(t["channel_id"])
            channel = self.bot.get_channel(cid) or await self.bot.fetch_channel(cid)
        except (discord.NotFound, discord.Forbidden) as exc:
            logger.warning("Scheduled task %s channel inaccessible: %s", t["id"], exc)
            if advance_schedule:
                store.mark_scheduled_task_ran(t["id"], next_run_at=None, status="channel_inaccessible")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error("Error resolving channel for scheduled task %s: %s", t["id"], exc)
            return False

        status = "ok"
        try:
            reply, actions = await asyncio.to_thread(
                scheduler.run_scheduled_task, t, generate_fn=tools._generate_with_tools
            )
            header = f"🤖 **Tugas Terjadwal [#{t['id']}] — {t['title']}** (<@{t['user_id']}>)"
            if reply:
                parts = chunk_text(f"{header}\n{reply}")
                for part in parts:
                    await channel.send(part)
                store.store_message(t["channel_id"], "assistant", reply, guild_id=t.get("guild_id"))
            elif actions:
                await channel.send(header)
            else:
                status = "empty"
                await channel.send(f"{header}\n_(Tidak ada output dari eksekusi tugas.)_")

            for act in actions:
                kind = act.get("type")
                if kind == "poll":
                    embed = poll.parse_poll({"poll_question": act["question"], "poll_choice": act["choices"]})
                    poll_msg = await channel.send(embed=embed)
                    for choice in act["choices"]:
                        await poll_msg.add_reaction(choice["choice_emoji"])
                elif kind in ("image", "file") and act.get("bytes"):
                    fname = act.get("filename") or ("generated.png" if kind == "image" else "output.txt")
                    await channel.send(file=discord.File(fp=io.BytesIO(act["bytes"]), filename=fname))
        except Exception as exc:  # noqa: BLE001
            status = f"error: {exc}"
            logger.error("Scheduled task %s failed: %s", t["id"], exc)

        if advance_schedule:
            nxt = scheduler.compute_next_run(t["schedule_spec"], t.get("tz") or "Asia/Jakarta")
            store.mark_scheduled_task_ran(t["id"], next_run_at=nxt, status=status)
        return status == "ok"

    @check_schedules.before_loop
    async def before_check_schedules(self) -> None:
        await self.bot.wait_until_ready()

    # ---- /reminders & /reminder_cancel ---------------------------------- #

    @app_commands.command(name="reminders", description="Lihat daftar pengingat kamu yang masih aktif.")
    async def list_reminders(self, interaction: discord.Interaction) -> None:
        items = store.list_reminders(str(interaction.user.id))
        if not items:
            await interaction.response.send_message(
                "Kamu tidak punya pengingat yang aktif.", ephemeral=True
            )
            return
        lines = []
        for r in items:
            rec = f" `🔁 {r['recurrence']}`" if r.get("recurrence") else ""
            lines.append(f"• `[#{r['id']}]` {r['text']}{rec} — <t:{r['remind_at']}:R>")
        body = "Pengingat kamu yang aktif:\n" + "\n".join(lines)
        await interaction.response.send_message(body[:1990], ephemeral=True)

    @app_commands.command(name="reminder_cancel", description="Batalkan pengingat milikmu berdasarkan ID.")
    @app_commands.describe(reminder_id="ID pengingat yang ingin dibatalkan (lihat lewat /reminders).")
    async def reminder_cancel(self, interaction: discord.Interaction, reminder_id: int) -> None:
        deleted = store.delete_reminder(reminder_id, str(interaction.user.id))
        if deleted:
            await interaction.response.send_message(
                f"Pengingat `[#{reminder_id}]` sudah dibatalkan 🗑️", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                f"Pengingat `[#{reminder_id}]` tidak ditemukan atau bukan milikmu.", ephemeral=True
            )

    # ---- /timezone ------------------------------------------------------ #

    @app_commands.command(name="timezone", description="Lihat atau atur zona waktu kamu untuk pengingat.")
    @app_commands.describe(tz="Nama zona waktu atau kota (mis. WIB, Asia/Jakarta, Tokyo, UTC). Kosongkan untuk melihat.")
    async def timezone_cmd(self, interaction: discord.Interaction, tz: str | None = None) -> None:
        uid = str(interaction.user.id)
        if not tz:
            current = store.get_timezone(uid)
            await interaction.response.send_message(
                f"Zona waktu kamu saat ini: **{current}** ({utilities.world_clock(current)})",
                ephemeral=True,
            )
            return
        resolved = utilities.resolve_timezone(tz)
        if not resolved:
            await interaction.response.send_message(
                f"Zona waktu `{tz}` tidak dikenal. Contoh: `WIB`, `WITA`, `WIT`, `Asia/Jakarta`, `Tokyo`, `UTC`.",
                ephemeral=True,
            )
            return
        store.set_timezone(uid, resolved)
        await interaction.response.send_message(
            f"Zona waktu kamu disetel ke **{resolved}** 🌍", ephemeral=True
        )

    # ---- /briefing ------------------------------------------------------ #

    @briefing.command(name="add", description="Jadwalkan briefing harian di channel ini (admin).")
    @app_commands.describe(
        time_hhmm="Jam pengiriman format 24-jam HH:MM (mis. 07:30).",
        topic="Topik yang dicari dan diringkas tiap hari (mis. 'berita teknologi Indonesia').",
        tz="Zona waktu (default Asia/Jakarta).",
    )
    async def briefing_add(
        self,
        interaction: discord.Interaction,
        time_hhmm: str,
        topic: str,
        tz: str = "Asia/Jakarta",
    ) -> None:
        if not _is_privileged(interaction):
            await interaction.response.send_message("Perintah ini hanya untuk admin server 🔒", ephemeral=True)
            return
        parsed = utilities.parse_hhmm(time_hhmm)
        if not parsed:
            await interaction.response.send_message("Format jam harus `HH:MM` (00:00–23:59).", ephemeral=True)
            return
        resolved_tz = utilities.resolve_timezone(tz)
        if not resolved_tz:
            await interaction.response.send_message(f"Zona waktu `{tz}` tidak dikenal.", ephemeral=True)
            return
        hour, minute = parsed
        gid = str(interaction.guild.id) if interaction.guild else None
        bid = store.add_briefing(
            str(interaction.channel_id),
            topic,
            hour,
            minute,
            guild_id=gid,
            timezone=resolved_tz,
            created_by=interaction.user.id,
        )
        await interaction.response.send_message(
            f"Briefing `[#{bid}]` dijadwalkan setiap hari pukul **{hour:02d}:{minute:02d}** ({resolved_tz}) untuk topik: *{topic}* 📰",
            ephemeral=True,
        )

    @briefing.command(name="list", description="Lihat daftar briefing terjadwal di server ini.")
    async def briefing_list(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild.id) if interaction.guild else None
        items = store.list_briefings(guild_id=gid) if gid else store.list_briefings(channel_id=str(interaction.channel_id))
        if not items:
            await interaction.response.send_message("Belum ada briefing terjadwal.", ephemeral=True)
            return
        lines = [
            f"• `[#{b['id']}]` **{b['hour']:02d}:{b['minute']:02d}** ({b['timezone']}) — {b['topic']} (<#{b['channel_id']}>)"
            for b in items
        ]
        await interaction.response.send_message("Briefing terjadwal:\n" + "\n".join(lines)[:1900], ephemeral=True)

    @briefing.command(name="remove", description="Hapus briefing terjadwal berdasarkan ID (admin).")
    @app_commands.describe(briefing_id="ID briefing yang ingin dihapus.")
    async def briefing_remove(self, interaction: discord.Interaction, briefing_id: int) -> None:
        if not _is_privileged(interaction):
            await interaction.response.send_message("Perintah ini hanya untuk admin server 🔒", ephemeral=True)
            return
        gid = str(interaction.guild.id) if interaction.guild else None
        ok = store.delete_briefing(briefing_id, guild_id=gid)
        await interaction.response.send_message(
            f"Briefing `[#{briefing_id}]` dihapus 🗑️" if ok else f"Briefing `[#{briefing_id}]` tidak ditemukan.",
            ephemeral=True,
        )

    # ---- /birthday ------------------------------------------------------ #

    @birthday.command(name="set", description="Simpan tanggal ulang tahunmu (format DD-MM).")
    @app_commands.describe(date_ddmm="Tanggal lahir format DD-MM (mis. 03-12 untuk 3 Desember).")
    async def birthday_set(self, interaction: discord.Interaction, date_ddmm: str) -> None:
        parsed = utilities.parse_birthday_ddmm(date_ddmm)
        if not parsed:
            await interaction.response.send_message(
                "Format tanggal tidak valid. Gunakan `DD-MM` (mis. `03-12`).", ephemeral=True
            )
            return
        month, day = parsed
        gid = str(interaction.guild.id) if interaction.guild else ""
        store.set_birthday(
            gid,
            str(interaction.user.id),
            month,
            day,
            label=interaction.user.display_name,
            channel_id=str(interaction.channel_id),
        )
        await interaction.response.send_message(
            f"Ulang tahunmu disimpan: **{day:02d}-{month:02d}** 🎂", ephemeral=True
        )

    @birthday.command(name="list", description="Lihat daftar ulang tahun yang tercatat di server ini.")
    async def birthday_list(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild.id) if interaction.guild else ""
        items = store.list_birthdays(gid)
        if not items:
            await interaction.response.send_message("Belum ada ulang tahun yang tercatat.", ephemeral=True)
            return
        lines = [
            f"• **{b['day']:02d}-{b['month']:02d}** — {b['label'] or ('<@' + str(b['user_id']) + '>')}"
            for b in items
        ]
        await interaction.response.send_message("🎂 Daftar ulang tahun:\n" + "\n".join(lines)[:1900], ephemeral=True)

    @birthday.command(name="remove", description="Hapus catatan ulang tahunmu.")
    async def birthday_remove(self, interaction: discord.Interaction) -> None:
        gid = str(interaction.guild.id) if interaction.guild else ""
        ok = store.delete_birthday(gid, str(interaction.user.id))
        await interaction.response.send_message(
            "Catatan ulang tahunmu sudah dihapus 🗑️" if ok else "Kamu belum mencatat ulang tahun.",
            ephemeral=True,
        )

    # ---- /tasks --------------------------------------------------------- #

    @tasks_group.command(name="list", description="Lihat daftar tugas agentic terjadwal.")
    async def tasks_list(self, interaction: discord.Interaction) -> None:
        is_adm = _is_privileged(interaction) and interaction.guild is not None
        items = store.list_scheduled_tasks(
            None if is_adm else str(interaction.user.id),
            channel_id=str(interaction.channel_id) if interaction.guild is not None else None,
        )
        if not items:
            await interaction.response.send_message("Belum ada tugas agentic terjadwal.", ephemeral=True)
            return
        lines = []
        for t in items:
            badge = "🟢 aktif" if t["enabled"] else "⏸️ nonaktif"
            desc = scheduler.describe_schedule(t["schedule_spec"])
            nxt = f"<t:{t['next_run_at']}:R>" if t.get("next_run_at") else "selesai"
            owner_tag = f", oleh <@{t['user_id']}>" if is_adm and str(t["user_id"]) != str(interaction.user.id) else ""
            lines.append(f"• `[#{t['id']}]` **{t['title']}** ({badge}, {desc}, jalan {t['run_count']}x{owner_tag}, berikutnya: {nxt})")
        await interaction.response.send_message(("🤖 Tugas terjadwal:\n" + "\n".join(lines))[:1990], ephemeral=True)

    @tasks_group.command(name="pause", description="Jeda sementara tugas terjadwal berdasarkan ID.")
    @app_commands.describe(task_id="ID tugas (lihat lewat /tasks list).")
    async def tasks_pause(self, interaction: discord.Interaction, task_id: int) -> None:
        owner = None if (_is_privileged(interaction) and interaction.guild is not None) else str(interaction.user.id)
        ok = store.set_scheduled_task_enabled(task_id, owner, False)
        await interaction.response.send_message(
            f"Tugas `[#{task_id}]` dijeda ⏸️" if ok else f"Tugas `[#{task_id}]` tidak ditemukan atau bukan milikmu.",
            ephemeral=True,
        )

    @tasks_group.command(name="resume", description="Aktifkan kembali tugas terjadwal yang dijeda.")
    @app_commands.describe(task_id="ID tugas (lihat lewat /tasks list).")
    async def tasks_resume(self, interaction: discord.Interaction, task_id: int) -> None:
        owner = None if (_is_privileged(interaction) and interaction.guild is not None) else str(interaction.user.id)
        t = store.get_scheduled_task(task_id, owner)
        if not t:
            await interaction.response.send_message(
                f"Tugas `[#{task_id}]` tidak ditemukan atau bukan milikmu.", ephemeral=True
            )
            return
        nxt = scheduler.compute_next_run(t["schedule_spec"], t.get("tz") or "Asia/Jakarta")
        if nxt is None:
            await interaction.response.send_message(
                f"Tugas `[#{task_id}]` bersifat sekali jalan dan sudah selesai.", ephemeral=True
            )
            return
        store.set_scheduled_task_enabled(task_id, owner, True, next_run_at=nxt)
        await interaction.response.send_message(
            f"Tugas `[#{task_id}]` diaktifkan lagi ▶️ (berikutnya: <t:{nxt}:R>).", ephemeral=True
        )

    @tasks_group.command(name="delete", description="Hapus tugas terjadwal berdasarkan ID.")
    @app_commands.describe(task_id="ID tugas yang ingin dihapus.")
    async def tasks_delete(self, interaction: discord.Interaction, task_id: int) -> None:
        owner = None if (_is_privileged(interaction) and interaction.guild is not None) else str(interaction.user.id)
        ok = store.delete_scheduled_task(task_id, owner)
        await interaction.response.send_message(
            f"Tugas `[#{task_id}]` dihapus 🗑️" if ok else f"Tugas `[#{task_id}]` tidak ditemukan atau bukan milikmu.",
            ephemeral=True,
        )

    @tasks_group.command(name="run", description="Jalankan tugas terjadwal sekarang juga.")
    @app_commands.describe(task_id="ID tugas yang ingin dijalankan.")
    async def tasks_run(self, interaction: discord.Interaction, task_id: int) -> None:
        t = store.get_scheduled_task(task_id, str(interaction.user.id))
        if not t:
            await interaction.response.send_message(
                f"Tugas `[#{task_id}]` tidak ditemukan atau bukan milikmu.", ephemeral=True
            )
            return
        await interaction.response.send_message(f"Menjalankan tugas `[#{task_id}]` **{t['title']}**… 🚀", ephemeral=True)
        await self._deliver_scheduled_task(t, advance_schedule=False)


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(RemindersCog(bot))
