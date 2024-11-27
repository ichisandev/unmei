import requests
import os
from dotenv import load_dotenv

load_dotenv()
headers = {"Authorization": f'Bearer {os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")}', "Content-Type": "application/json"}


def get_user_info(user_id):
    return requests.get(url=f"https://api.line.me/v2/bot/profile/{user_id}", headers=headers)
