import pydantic
import ast
import discord

from ..chatbot import memory, gemini

emoji_numbers = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


class PollRequest(pydantic.BaseModel):
    poll_question: str = pydantic.Field(description="buat pertanyaan kurang dari 20 kata")
    poll_choice: list[str] = pydantic.Field(description="minimal 2 pilihan, maksimal 10 pilihan")


def parse_poll(response):
    title = "📊 " + response["poll_question"]
    description = "\n".join(f"{emoji_numbers[index]} {choice}" for index, choice in enumerate(response["poll_choice"]))
    embed = discord.Embed(title=title, description=description, color=discord.Color.blue())
    return embed


async def main(message):
    prompt = memory.get_chat_history(str(message.channel.id))
    response = gemini.model.generate_content(
        prompt,
        generation_config=gemini.genai.GenerationConfig(
            response_mime_type="application/json", response_schema=PollRequest, max_output_tokens=500
        ),
    )
    response = ast.literal_eval(response.text)
    embed = parse_poll(response)
    poll_message = await message.channel.send(embed=embed)
    for index in range(len(response["poll_choice"])):
        await poll_message.add_reaction(emoji_numbers[index])
    return
