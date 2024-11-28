import requests
import os
from dotenv import load_dotenv

load_dotenv()
headers = {"Authorization": f'Bearer {os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")}', "Content-Type": "application/json"}


def get_user_info(user_id):
    return requests.get(url=f"https://api.line.me/v2/bot/profile/{user_id}", headers=headers)


def get_display_name(args):
    try:
        return get_user_info(args.events[0]["source"]["userId"]).json()["displayName"]
    except:
        return "user"


def get_chatroom_id(args):
    if args.events[0]["source"]["type"] == "group":
        return args.events[0]["source"]["groupId"]
    else:
        return args.events[0]["source"]["userId"]
