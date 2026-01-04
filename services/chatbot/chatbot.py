import re
import textwrap
import google.generativeai as genai

from services.embed_component import generate_bounding_box

from . import memory, gemini, content_fetcher
from ..agents import link_reader


def get_image_prompt(message):
    prompt = [
        {"mime_type": "image/jpeg", "data": content_fetcher.get_image_base64(attachment.url)}
        for attachment in message.attachments
    ]
    prompt.append(message.content)
    return prompt


def get_link_prompt(message):
    links = re.findall(r"https://[^\s\"'>]+", str(message.content))
    images = [link_reader.get_link_ss(link) for link in links]
    prompt = [{"mime_type": "image/jpeg", "data": image} for image in images]
    prompt.append(message.content)
    return prompt


async def main(message):
    if message.attachments:
        if "tandain" in str(message.content).lower():
            await generate_bounding_box.send_bounding_box(message)
            return
        else:
            prompt = get_image_prompt(message)
    # elif "https" in str(message.content):
    #     prompt = get_link_prompt(message)
    else:
        prompt = memory.get_chat_history(str(message.channel.id))

    result = gemini.model.generate_content(
        prompt
    )
    result_filtered = result.text.replace("unmei-chan: ", "").replace("Unmei-chan: ", "").replace("UNMEI-CHAN: ", "").replace("mei-chan: ", "")
    for response_part in textwrap.wrap(result_filtered, 1999, expand_tabs=False, replace_whitespace=False, drop_whitespace=False,):
        await message.channel.send(response_part)
    return
