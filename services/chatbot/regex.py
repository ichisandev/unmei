from utils import config

names = "|".join(config.NICKNAME_LIST)

# struct a regex string that will be used to call the bot
CHATBOT_CALLER = f"\s({names})" + r"\b|\b" + f"({names})\s|\A({names})|@({names})"
