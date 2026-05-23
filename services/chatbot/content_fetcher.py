"""Image download for Gemini multimodal prompts."""

import httpx


def get_image_bytes(image_url):
    """Download an image from a URL and return its raw bytes."""
    return httpx.get(image_url).content
