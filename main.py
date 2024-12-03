import discord
import os
import random
import re
from services.chatbot import memory
from dotenv import load_dotenv
import google.generativeai as genai

load_dotenv()

intents = discord.Intents.default()
intents.messages = True
intents.message_content = True

client = discord.Client(intents=intents)

genai.configure(api_key=os.environ.get("GEMINI_API_KEY"))
token = os.getenv("DISCORD_TOKEN")

system_instruction = """
Kamu adalah sahabat di server discord ini yang bernama unmei-chan
Kamu harus menjawab pesan dengan nada sadis"""

model = genai.GenerativeModel(
    model_name="gemini-1.5-flash",
    system_instruction=system_instruction,
)


@client.event
async def on_ready():
    print("Logged in as a bot {0.user}".format(client))


@client.event
async def on_message(message):
    username = str(message.author).split("#")[0]
    channel = str(message.channel.name)
    user_message = str(message.content)
    memory.store_message(chatroom_id=str(message.channel.id), message=f"{username}: {user_message}")
    print(message)
    print(str(message.channel.id))
    print(memory.get_chat_history(str(message.channel.id)))
    if message.author == client.user:
        return

    engage_api = re.search(
        r"\s(unmei-chan|mei|mei-chan)\b|\b(unmei-chan|mei|mei-chan)\s|\A(unmei-chan|mei|mei-chan)|@(unmei-chan|mei|mei-chan)",
        user_message.lower(),
    )
    if engage_api:
        prompt = memory.get_chat_history(str(message.channel.id))
        result = model.generate_content(
            prompt,
        )
        await message.channel.send(result.text)
        # if user_message.lower() == "hello" or user_message.lower() == "hi":
        #     await message.channel.send(f"Hello {username}")
        #     return
        # elif user_message.lower() == "bye":
        #     await message.channel.send(f"Bye {username}")
        # elif user_message.lower() == "tell me a joke":
        #     jokes = [
        #         " Can someone please shed more\
        #     light on how my lamp got stolen?",
        #         "Why is she called llene? She\
        #              stands on equal legs.",
        #         "What do you call a gazelle in a \
        #              lions territory? Denzel.",
        #     ]
        #     await message.channel.send(random.choice(jokes))


client.run("MTMxMjk2MTY1OTA2NDU1MzQ5Mw.GFKClP.-tMQRrpcZ-Q94_9IG6RuouXEqxctwXMU7wfjEg")
