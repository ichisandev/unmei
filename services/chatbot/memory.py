from collections import deque

from utils import config

# Dictionary to store chat histories per chatroom
chat_histories = {}
last_chat_history = {}
args_histories = {}


def store_message(chatroom_id, message):
    # If chatroom doesn't exist, initialize it with a deque
    if chatroom_id not in chat_histories:
        chat_histories[chatroom_id] = deque(maxlen=config.MAX_MESSAGES)

    # Append the message to the chatroom's history
    chat_histories[chatroom_id].append(message)


def get_chat_history(chatroom_id):
    return "".join(f"{chat}\n" for chat in chat_histories[chatroom_id])


def store_args(args):
    args_histories[args.chatroom_id] = args


def get_args(chatroom_id):
    return args_histories[chatroom_id]
