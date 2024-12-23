import discord
import os
from dotenv import load_dotenv

from routers import main_router
from utils.intent import intents

load_dotenv()
client = discord.Client(intents=intents)
token = os.getenv("DISCORD_TOKEN")


@client.event
async def on_ready():
    print("Logged in as a bot {0.user}".format(client))


@client.event
async def on_message(message):
    await main_router.route(message)


client.run(os.environ.get("DISCORD_TOKEN"))
