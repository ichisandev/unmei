"""Per-channel chat history storage using bounded deques."""

from collections import deque

from utils import config

# Dictionary to store chat histories per chatroom
chat_histories = {}


def store_message(chatroom_id, message):
    """Append a message to a channel's history, creating it if needed."""
    if chatroom_id not in chat_histories:
        chat_histories[chatroom_id] = deque(maxlen=config.MAX_MESSAGES)
    chat_histories[chatroom_id].append(message)


def get_chat_history(chatroom_id):
    """Return the chat history for a channel as a single string, or empty string if none."""
    if chatroom_id not in chat_histories:
        return ""
    return "".join(f"{chat}\n" for chat in chat_histories[chatroom_id])
