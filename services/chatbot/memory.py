from collections import deque

from utils import config

# Dictionary to store chat histories per chatroom
chat_histories = {}


def store_message(chatroom_id, message):
    if chatroom_id not in chat_histories:
        chat_histories[chatroom_id] = deque(maxlen=config.MAX_MESSAGES)
    chat_histories[chatroom_id].append(message)


def get_chat_history(chatroom_id):
    if chatroom_id not in chat_histories:
        return ""
    return "".join(f"{chat}\n" for chat in chat_histories[chatroom_id])
