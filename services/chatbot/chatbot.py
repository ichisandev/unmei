import textwrap

from google.genai import types

from services.embed_component import generate_bounding_box
from . import memory, gemini, content_fetcher


def get_image_prompt(message):
    prompt = [
        {"mime_type": "image/jpeg", "data": content_fetcher.get_image_base64(attachment.url)}
        for attachment in message.attachments
    ]
    prompt.append(message.content)
    return prompt


async def main(message):
    tools = None
    if message.attachments:
        if "tandain" in str(message.content).lower():
            await generate_bounding_box.send_bounding_box(message)
            return
        else:
            prompt = get_image_prompt(message)
    elif "https" in str(message.content):
        prompt = str(message.content)
        tools = [types.Tool(url_context=types.UrlContext())]
    else:
        prompt = memory.get_chat_history(str(message.channel.id))

    result = gemini.generate_content(prompt, tools=tools)
    if result is None:
        await message.channel.send("Maaf, aku lagi nggak bisa jawab sekarang 😔")
        return
    result_filtered = result.text.replace("unmei-chan: ", "").replace("Unmei-chan: ", "").replace("UNMEI-CHAN: ", "").replace("mei-chan: ", "")
    for response_part in textwrap.wrap(result_filtered, 1999, expand_tabs=False, replace_whitespace=False, drop_whitespace=False):
        await message.channel.send(response_part)
