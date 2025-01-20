import random

from . import memory
from utils import config

def gacha(message):
    chance = list(range(memory.chat_histories[str(message.channel.id)]["counter"] - config.AUTOCHAT_START_RATE))
    rate = config.AUTOCHAT_SURE_RATE
    rng = random.randint(1, rate)
    if rng in chance:
        memory.chat_histories[str(message.channel.id)]["counter"] = 0
        return True
    else:
        return False

