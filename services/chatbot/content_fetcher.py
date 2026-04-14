"""Image download and base64 encoding for Gemini multimodal prompts."""

import httpx
import base64


def get_image_base64(image_url):
    """Download an image from a URL and return its base64-encoded string."""
    image = httpx.get(image_url)
    image_data = base64.b64encode(image.content).decode("utf-8")
    return image_data
