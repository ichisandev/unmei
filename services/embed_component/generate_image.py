"""AI image generation from text prompts using Gemini."""

import io
import discord
from pydantic_ai import Agent
from google.genai import types

from utils import config
from utils.logger import logger
from services.chatbot import memory, gemini

trigger_words = ["gambarkan", "gambarin"]
generate_image_prompt = """
Kamu adalah gadis yang sangat bersahabat dan loyal bernama unmei-chan.
Kamu adalah pembuat image prompt.
Responlah hanya image prompt yang singkat dan jelas dalam bahasa inggris.
Fokuskan image prompt pada permintaan terakhir.
"""

agent = Agent(
    model=config.GENAI_MODEL,
    system_prompt=generate_image_prompt,
)


async def main(message):
    """Generate an image from the user's prompt and send it to the channel.

    If "gambarkan" is in the message, uses the message text directly as the prompt.
    Otherwise, uses chat history to generate an image prompt via pydantic-ai agent.
    """
    if "gambarkan" in str(message.content).lower():
        image_prompt = str(message.content).lower().replace("unmei-chan", "").replace("mei", "")
    else:
        prompt = memory.get_chat_history(str(message.channel.id))
        agent_response = await agent.run(prompt)
        image_prompt = agent_response.data.lower().replace("unmei-chan", "").replace("mei", "")
    await message.channel.send(image_prompt)
    response = gemini.client.models.generate_content(
        model="models/gemini-2.0-flash-exp",
        contents=image_prompt,
        config=types.GenerateContentConfig(response_modalities=['Text', 'Image'])
    )
    try:
        for part in response.candidates[0].content.parts:
            if part.text is not None:
                await message.channel.send(part.text)
            if part.inline_data is not None:
                with io.BytesIO(part.inline_data.data) as file:
                    await message.channel.send(file=discord.File(file, "generated_image.png"))
    except Exception as e:
        logger.error(f"Image generation error: {e}")
        await message.channel.send("Image generation error, your request might be inappropriate")
