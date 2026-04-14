"""Entry point for the unmei-chan Discord bot."""

import discord
import os
from dotenv import load_dotenv

from routers import main_router
from utils.intent import intents

load_dotenv()
client = discord.Client(intents=intents)


@client.event
async def on_ready():
    """Log bot identity when connected to Discord."""
    print("Logged in as a bot {0.user}".format(client))


@client.event
async def on_message(message):
    """Forward incoming messages to the router."""
    await main_router.route(message)

client.run(os.environ.get("DISCORD_TOKEN"))
