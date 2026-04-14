"""Gemini API client with exponential backoff retry logic."""

import os
import time
from google import genai
from google.genai import types
from google.api_core import exceptions
from dotenv import load_dotenv
from utils import config
from utils.logger import logger

load_dotenv()

client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY"))


def generate_content(prompt, tools=None):
    """Send a prompt to Gemini and return the response, retrying on rate limits.

    Args:
        prompt: Text, multimodal content, or chat history to send.
        tools: Optional list of Gemini tools (e.g. URL Context).

    Returns:
        GenerateContentResponse on success, None if max retries exceeded.
    """
    cfg = types.GenerateContentConfig(system_instruction=config.SYSTEM_INSTRUCTION)
    if tools:
        cfg.tools = tools
    retries = 0
    max_retries = 3
    while retries < max_retries:
        try:
            return client.models.generate_content(
                model=config.GENAI_MODEL,
                contents=prompt,
                config=cfg,
            )
        except exceptions.ResourceExhausted:
            retries += 1
            wait = 2 ** retries
            logger.warning(f"Rate limit hit. Retrying in {wait}s... ({retries}/{max_retries})")
            time.sleep(wait)
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            raise
    logger.error("Max retries reached for Gemini API.")
    return None
