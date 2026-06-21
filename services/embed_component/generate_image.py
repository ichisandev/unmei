"""AI image generation via OpenRouter (chat completions with modalities)."""

import os
import discord
import httpx
from utils.logger import logger

IMAGE_BASE_URL = os.environ.get("IMAGE_BASE_URL", "")
IMAGE_API_KEY = os.environ.get("IMAGE_API_KEY", "")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "")

trigger_words = ["gambarkan", "gambarin"]


async def main(message):
    """Generate an image from the user's prompt."""
    if not IMAGE_BASE_URL or not IMAGE_MODEL:
        await message.channel.send("Maaf, fitur generate gambar belum tersedia di mode ini 😔")
        return

    prompt = str(message.content)
    for word in trigger_words:
        prompt = prompt.replace(word, "").strip()

    try:
        resp = httpx.post(
            f"{IMAGE_BASE_URL}/chat/completions",
            json={
                "model": IMAGE_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "modalities": ["image", "text"],
            },
            headers={"Authorization": f"Bearer {IMAGE_API_KEY}"},
            timeout=120,
        )
        resp.raise_for_status()
        data = resp.json()
        msg = data["choices"][0]["message"]

        if msg.get("images"):
            # base64 data URL from OpenRouter
            image_url = msg["images"][0]["image_url"]["url"]
            # Discord can't embed base64, need to send as file
            import base64
            b64_data = image_url.split(",", 1)[1]
            img_bytes = base64.b64decode(b64_data)
            file = discord.File(fp=__import__("io").BytesIO(img_bytes), filename="generated.png")
            await message.channel.send(file=file)
        else:
            text = msg.get("content", "Gagal generate gambar, tidak ada output.")
            await message.channel.send(text[:2000])
    except Exception as e:
        logger.error(f"Image generation failed: {e}")
        await message.channel.send(f"Gagal generate gambar: {e}")
