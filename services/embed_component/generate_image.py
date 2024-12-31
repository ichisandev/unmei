import os
import requests
import io
import discord
from pydantic_ai import Agent
from openai import OpenAI

from utils import config
from services.chatbot import memory

trigger_words = ["gambar", "ilustrasi"]
generate_image_prompt = """
Kamu adalah gadis yang sangat bersahabat dan loyal bernama unmei-chan.
Kamu adalah pembuat image prompt.
Fokuskan image prompt pada permintaan terakhir.
"""

client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
agent = Agent(
    model=config.GENAI_MODEL,
    system_prompt=generate_image_prompt,
)


async def main(message):
    prompt = memory.get_chat_history(str(message.channel.id))
    agent_response = await agent.run(prompt)
    image_prompt = agent_response.data
    print(image_prompt)
    response = client.images.generate(size="1024x1024", prompt=image_prompt)
    image_url = response.data[0].url
    image_bytes = requests.get(image_url).content
    with io.BytesIO(image_bytes) as file:
        await message.channel.send(file=discord.File(file, "generated_image.png"))
    return
