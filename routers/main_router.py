"""Top-level message router that delegates to the message router."""

from . import message_router


async def route(message):
    """Route a Discord message if it exists."""
    if message:
        await message_router.route(message)
