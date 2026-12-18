"""Entry point for unmei-chan (v2, persistent memory).

Uses ``commands.Bot`` so the app-command tree and cogs work. Chat is an ambient
``on_message`` listener inside ``cogs.chat.ChatCog`` (additive — the bot's own
``on_message`` still runs so prefix commands like ``!sync`` dispatch). Admin and
memory controls are slash commands in ``cogs.admin`` / ``cogs.memory``.
"""

import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from utils.intent import intents
from utils.logger import logger
from memory import store
from services.chatbot import embeddings, llm, media

load_dotenv()

COGS = ("cogs.chat", "cogs.admin", "cogs.memory", "cogs.reminders")


class Unmei(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def setup_hook(self):
        # Persistent memory must be ready before any listener fires.
        store.init()
        llm.load_persisted_model()
        logger.info("Memory db: %s (model: %s)", store.DB_PATH, llm.get_model())
        for ext in COGS:
            await self.load_extension(ext)
            logger.info("Loaded %s", ext)
        # Slash commands register on the owner's first `!sync`, not here —
        # syncing on every startup risks app-command rate-limit lockouts.

    async def close(self):
        try:
            await super().close()
        finally:
            llm.close_client()
            embeddings.close_client()
            media.close_client()
            store.close()


bot = Unmei()


@bot.event
async def on_ready():
    logger.info("Logged in as %s", bot.user)


if __name__ == "__main__":
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        raise SystemExit("DISCORD_TOKEN not set")
    bot.run(token)
