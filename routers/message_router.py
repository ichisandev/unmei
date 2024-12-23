import re

from utils import logger, config
from services.chatbot import memory, chatbot, regex


async def route(message):
    username = str(message.author).split("#")[0]
    user_message = str(message.content)
    if message.attachments:
        user_message += " *mengirim attachment*"
    memory.store_message(chatroom_id=str(message.channel.id), message=f"{username}: {user_message}")
    logger.message_print(message)

    if config.BOT_NAME in str(message.author):
        return

    engage_chatbot = re.search(regex.CHATBOT_CALLER, user_message.lower())

    if engage_chatbot:
        await chatbot.main(message)
