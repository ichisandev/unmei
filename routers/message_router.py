from os import wait
import re
import traceback

from utils import logger, config
from services.chatbot import memory, chatbot, regex, autochat
from services.embed_component import poll, generate_image


async def route(message):
    auto_chatbot = False
    username = str(message.author).split("#")[0]
    user_message = str(message.content)
    if message.attachments:
        user_message += " *mengirim attachment*"
    memory.store_message(chatroom_id=str(message.channel.id), message=f"{username}: {user_message}")
    logger.message_print(message)

    if config.BOT_NAME in str(message.author):
        return
    
    if message.author.id in config.ADMIN_IDS:
        if str(message.content).startswith("exec"):
            command = str(message.content).replace("exec ", "")
            try:
                if command.startswith("print"):
                    command = command.replace("print ", "")
                    await message.channel.send(eval(command))
                else:
                    exec(command)
                    await message.channel.send("exec success")
                return
            except Exception as e:
                traceback.print_exc()
                result = get_serializable_dict(e.__dict__)
                await message.channel.send("exec failed")
                await message.channel.send(result)
                return

    engage_chatbot = re.search(regex.get_regex(), user_message.lower())
    try:
        if str(message.channel.name).lower() in config.AUTOCHAT_CHANNEL:
            if memory.chat_histories[str(message.channel.id)]["counter"]>=config.AUTOCHAT_START_RATE:
                auto_chatbot = autochat.gacha(message)
    except:
        pass
    if engage_chatbot or auto_chatbot:
        memory.chat_histories[str(message.channel.id)]["counter"] = 0
        try:
            if "poll" in str(message.content).lower():
                await poll.main(message)
            elif any(word in str(message.content).lower() for word in generate_image.trigger_words):
                await generate_image.main(message)
            else:
                await chatbot.main(message)
        except Exception as e:
            traceback.print_exc()
            result = get_serializable_dict(e.__dict__)
            await message.channel.send(result)
            return


def get_serializable_dict(json_obj):
    import json

    serializable_dict = {}
    for key, value in json_obj.items():
        try:
            json.dumps(value)
            serializable_dict[key] = value
        except Exception:
            pass
    return serializable_dict
