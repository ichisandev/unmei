"""Core chatbot logic: builds prompts and sends LLM responses to Discord."""

import os
import textwrap
import base64
import httpx

from services.embed_component import generate_bounding_box
from . import memory, gemini, websearch

VISION_BASE_URL = os.environ.get("VISION_BASE_URL", os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"))
VISION_API_KEY = os.environ.get("VISION_API_KEY", os.environ.get("LLM_API_KEY", "ollama"))
VISION_MODEL = os.environ.get("VISION_MODEL", os.environ.get("LLM_MODEL", "gemma4:e2b"))

SEARCH_TRIGGERS = ["cari", "search", "apa itu", "siapa", "kapan", "dimana",
                   "how to", "what is", "who is", "when", "where", "berita",
                   "news", "harga", "price", "cuaca", "weather", "terbaru", "latest"]


def needs_search(text):
    """Detect if the message likely needs web search."""
    lower = text.lower()
    return any(t in lower for t in SEARCH_TRIGGERS)


def get_image_description(image_url, user_text):
    """Download image and get description via vision model."""
    img_data = httpx.get(image_url, timeout=30).content
    b64 = base64.b64encode(img_data).decode()
    resp = httpx.post(f"{VISION_BASE_URL}/chat/completions", json={
        "model": VISION_MODEL,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": user_text or "Describe this image"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
        ]}]
    }, headers={"Authorization": f"Bearer {VISION_API_KEY}"},
    timeout=120)
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


async def main(message):
    """Process a Discord message and send an LLM-generated response."""
    if message.attachments:
        if "tandain" in str(message.content).lower():
            await generate_bounding_box.send_bounding_box(message)
            return
        try:
            desc = get_image_description(
                message.attachments[0].url,
                message.content or "Describe this image in detail"
            )
            await message.channel.send(desc[:2000])
        except Exception as e:
            await message.channel.send(f"Gagal baca gambar: {e}")
        return

    user_text = str(message.content)

    # Web search agent: inject search results into context
    search_context = None
    if needs_search(user_text):
        search_context = websearch.search(user_text)

    prompt = memory.get_chat_history(str(message.channel.id))

    # If we have search results, prepend them as context
    if search_context:
        if isinstance(prompt, list):
            prompt = "\n".join(prompt)
        prompt = f"[Hasil pencarian web untuk konteks]\n{search_context}\n\n[Percakapan]\n{prompt}"

    result = gemini.generate_content(prompt)
    if result is None:
        await message.channel.send("Maaf, aku lagi nggak bisa jawab sekarang 😔")
        return
    result_filtered = result.text.replace("unmei-chan: ", "").replace("Unmei-chan: ", "").replace("UNMEI-CHAN: ", "").replace("mei-chan: ", "")
    for response_part in textwrap.wrap(result_filtered, 1999, expand_tabs=False, replace_whitespace=False, drop_whitespace=False):
        await message.channel.send(response_part)
