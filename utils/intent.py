"""Gateway intents. message_content is privileged and must also be enabled in the
Discord Developer Portal (Bot tab -> Privileged Gateway Intents)."""

import discord

intents = discord.Intents.default()
intents.messages = True
intents.message_content = True
