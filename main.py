import discord
import os
import asyncio
from dotenv import load_dotenv

from routers import main_router
from utils.intent import intents
from services.chatbot import memory

load_dotenv()
client = discord.Client(intents=intents)
token = os.getenv("DISCORD_TOKEN")


@client.event
async def on_ready():
    print("Logged in as a bot {0.user}".format(client))
    memory.clear_counter_scheduler.enter(10, 1, memory.clear_counter, (memory.clear_counter_scheduler,))
    asyncio.create_task(memory.run_cc_scheduler())

@client.event
async def on_message(message):
    await main_router.route(message)

client.run(os.environ.get("DISCORD_TOKEN"))
