from . import message_router


async def route(message):
    if message:
        await message_router.route(message)
