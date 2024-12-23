from . import memory, gemini, content_fetcher


def get_image_prompt(message):
    prompt = [
        {"mime_type": "image/jpeg", "data": content_fetcher.get_image_base64(attachment.url)}
        for attachment in message.attachments
    ]
    prompt.append(message.content)
    return prompt


async def main(message):
    if message.attachments:
        prompt = get_image_prompt(message)
    else:
        prompt = memory.get_chat_history(str(message.channel.id))

    result = gemini.model.generate_content(
        prompt,
    )
    result_filtered = result.text.replace("unmei-chan: ", "").replace("mei-chan: ", "")
    await message.channel.send(result_filtered)
    return
