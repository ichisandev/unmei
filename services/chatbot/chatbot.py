from . import memory, gemini


async def main(message):
    prompt = memory.get_chat_history(str(message.channel.id))
    result = gemini.model.generate_content(
        prompt,
    )
    result_filtered = result.text.replace("unmei-chan: ", "").replace("mei-chan: ", "")
    await message.channel.send(result_filtered)
    return
