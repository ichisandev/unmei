"""Vision + chat helper functions shared by the chat cog.

The end-to-end message flow lives in ``cogs.chat.ChatCog``; this module only
provides the pure/transport helpers it reuses: image description via the vision
model, and name-prefix stripping.
"""

import base64
import os

import httpx

VISION_BASE_URL = os.environ.get("VISION_BASE_URL", os.environ.get("LLM_BASE_URL", "http://localhost:11434/v1"))
VISION_API_KEY = os.environ.get("VISION_API_KEY", os.environ.get("LLM_API_KEY", "ollama"))
VISION_MODEL = os.environ.get("VISION_MODEL", os.environ.get("LLM_MODEL", "gemma4:e2b"))
DIRECT_VISION = os.environ.get("DIRECT_VISION", "0").strip().lower() in ("1", "true", "yes")

_NAME_PREFIXES = ("unmei-chan:", "Unmei-chan:", "UNMEI-CHAN:", "mei-chan:")


def fetch_image_data_uri(image_url: str, content_type: str | None = None) -> str:
    """Download an image URL and return a base64 ``data:`` URI."""
    resp = httpx.get(image_url, timeout=30)
    resp.raise_for_status()
    mime = (content_type or resp.headers.get("content-type") or "image/jpeg").split(";", 1)[0].strip()
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    b64 = base64.b64encode(resp.content).decode()
    return f"data:{mime};base64,{b64}"


def get_image_description(image_url, user_text):
    """Describe an attached image via the vision model."""
    data_uri = fetch_image_data_uri(image_url)
    resp = httpx.post(
        f"{VISION_BASE_URL}/chat/completions",
        json={
            "model": VISION_MODEL,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": user_text or "Describe this image"},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]}],
        },
        headers={"Authorization": f"Bearer {VISION_API_KEY}"},
        timeout=120,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def _strip_name_prefix(text: str) -> str:
    for p in _NAME_PREFIXES:
        text = text.replace(p + " ", "").replace(p, "")
    return text
