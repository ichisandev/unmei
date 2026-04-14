"""Message router that stores chat history and dispatches to the appropriate service."""

import re
import traceback

from utils import config
from utils.logger import logger
from services.chatbot import memory, chatbot, regex
from services.embed_component import poll, generate_image


async def route(message):
    """Store the message in history and route to chatbot, poll, or image generation.

    Ignores messages from the bot itself. Only engages when the bot's name is mentioned.
    """
    username = str(message.author).split("#")[0]
    user_message = str(message.content)
    if message.attachments:
        user_message += " *mengirim attachment*"
    memory.store_message(chatroom_id=str(message.channel.id), message=f"{username}: {user_message}")

    if config.BOT_NAME in str(message.author):
        return

    engage_chatbot = re.search(regex.get_regex(), user_message.lower())
    if not engage_chatbot:
        return

    try:
        if "poll" in str(message.content).lower():
            await poll.main(message)
        elif any(word in str(message.content).lower() for word in generate_image.trigger_words):
            await generate_image.main(message)
        else:
            await chatbot.main(message)
    except Exception as e:
        logger.error(f"Error handling message: {traceback.format_exc()}")
        await message.channel.send("Maaf, terjadi kesalahan 😔")
