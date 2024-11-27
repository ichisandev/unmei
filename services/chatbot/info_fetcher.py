import requests


def get_user_info(user_id):
    return requests.get(url=f"https://api.line.me/v2/bot/profile/{user_id}")
