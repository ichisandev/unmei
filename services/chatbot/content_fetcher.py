import requests
import os
import base64
from dotenv import load_dotenv
from io import BytesIO
from services.llm import openai

load_dotenv()
headers = {"Authorization": f'Bearer {os.environ.get("LINE_CHANNEL_ACCESS_TOKEN")}', "Content-Type": "application/json"}


def get_image_description(image_id):
    image_content = requests.get(
        url=f"https://api-data.line.me/v2/bot/message/{image_id}/content", headers=headers
    ).content
    image_bytes = BytesIO(image_content).getvalue()
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")
    image_url = f"data:image/jpeg;base64,{image_base64}"
    response = openai.main(
        openai.OpenAIRequest(
            system_content="kamu adalah pendeskripsi gambar",
            prompt="deskripsikan gambar berikut",
            image_urls=[image_url],
        )
    )["response"]
    return response
