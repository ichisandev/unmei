import re
import google.generativeai as genai
import traceback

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
        prompt = get_image_prompt(message)
    elif "https" in str(message.content):
        prompt = get_link_prompt(message)
    else:
        prompt = memory.get_chat_history(str(message.channel.id))

    result = gemini.model.generate_content(
        prompt, generation_config=genai.types.GenerationConfig(max_output_tokens=500)
    )
    result_filtered = result.text.replace("unmei-chan: ", "").replace("mei-chan: ", "")
    try:
        await message.channel.send(result_filtered)
    except Exception as e:
        traceback.print_exc()
        result = get_serializable_dict(e.__dict__)
        await message.channel.send(result)
    return


def get_serializable_dict(json_obj):
    import json

    serializable_dict = {}
    for key, value in json_obj.items():
        try:
            json.dumps(value)
            serializable_dict[key] = value
        except Exception:
            pass
    return serializable_dict
