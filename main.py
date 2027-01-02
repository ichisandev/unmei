"""Entry point for unmei-chan (v2, persistent memory).

Uses ``commands.Bot`` so the app-command tree and cogs work. Chat is an ambient
``on_message`` listener inside ``cogs.chat.ChatCog`` (additive — the bot's own
``on_message`` still runs so prefix commands like ``!sync`` dispatch). Admin and
memory controls are slash commands in ``cogs.admin`` / ``cogs.memory``.
"""

import os
import time

import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv

from utils.intent import intents
from utils.logger import logger
from memory import store
from services.chatbot import embeddings, llm, media

load_dotenv()

COGS = ("cogs.chat", "cogs.admin", "cogs.memory", "cogs.reminders")
_HEALTH_FILE = "/tmp/unmei-healthy"


def _touch_health() -> None:
    try:
        with open(_HEALTH_FILE, "w", encoding="utf-8") as f:
            f.write(str(int(time.time())))
    except OSError:
        pass


def _clear_health() -> None:
    try:
        os.unlink(_HEALTH_FILE)
    except OSError:
        pass


class Unmei(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    @tasks.loop(seconds=20)
    async def _heartbeat(self):
        if self.is_ready() and not self.is_closed():
            _touch_health()

    async def setup_hook(self):
        # Clear any stale heartbeat left by an unclean exit before readiness.
        _clear_health()
        # Persistent memory must be ready before any listener fires.
        store.init()
        llm.load_persisted_model()
        logger.info("Memory db: %s (model: %s)", store.DB_PATH, llm.get_model())
        for ext in COGS:
            await self.load_extension(ext)
            logger.info("Loaded %s", ext)
        if not self._heartbeat.is_running():
            self._heartbeat.start()
        # Slash commands register on the owner's first `!sync`, not here —
        # syncing on every startup risks app-command rate-limit lockouts.

    async def close(self):
        if self._heartbeat.is_running():
            self._heartbeat.cancel()
        try:
            await super().close()
        finally:
            _clear_health()
            llm.close_client()
            embeddings.close_client()
            media.close_client()
            store.close()


bot = Unmei()


@bot.event
async def on_ready():
    _touch_health()
    logger.info("Logged in as %s", bot.user)


if __name__ == "__main__":
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN not set")
    _clear_health()
    bot.run(token)
