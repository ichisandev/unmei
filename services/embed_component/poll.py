"""Poll creation from recent conversation using the LLM."""

import json

import discord

from services.chatbot import llm
from memory import store

POLL_PROMPT = (
    "Berdasarkan percakapan berikut, buat poll dalam format JSON:\n"
    '{"poll_question": "pertanyaan (maks 250 karakter)", '
    '"poll_choice": [{"choice": "pilihan", "choice_emoji": "emoji"}]}\n'
    "Minimal 2 pilihan, maksimal 10. Respond HANYA dengan JSON, tanpa teks lain."
)


def parse_poll(data):
    title = "📊 " + data["poll_question"]
    description = "\n".join(f"{c['choice_emoji']} {c['choice']}" for c in data["poll_choice"])
    return discord.Embed(title=title, description=description, color=discord.Color.blue())


async def main(message):
    channel_id = str(message.channel.id)
    turns = store.recent_messages(channel_id, 20)
    transcript = "\n".join(f"{t['author'] or 'bot'}: {t['content']}" for t in turns)

    result = llm.chat([
        {"role": "system", "content": POLL_PROMPT},
        {"role": "user", "content": f"Percakapan:\n{transcript}"},
    ])
    if result is None:
        await message.channel.send("Maaf, gagal membuat poll 😔")
        return

    try:
        data = json.loads(result.strip().removeprefix("```json").removesuffix("```").strip())
        embed = parse_poll(data)
        poll_message = await message.channel.send(embed=embed)
        for choice in data["poll_choice"]:
            await poll_message.add_reaction(choice["choice_emoji"])
    except (json.JSONDecodeError, KeyError):
        await message.channel.send(f"Gagal parse poll: {result[:200]}")
