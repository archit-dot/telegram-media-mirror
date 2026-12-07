from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer

from config.settings import (
    BOT_TOKEN,
    LOCAL_BOT_API_IS_LOCAL,
    LOCAL_BOT_API_URL,
    REQUEST_TIMEOUT,
)


def create_session() -> AiohttpSession:
    """Create an AiohttpSession configured for standard or local Bot API."""

    if LOCAL_BOT_API_URL:
        api_server = TelegramAPIServer.from_base(
            LOCAL_BOT_API_URL,
            is_local=LOCAL_BOT_API_IS_LOCAL,
        )
        return AiohttpSession(
            api=api_server,
            timeout=REQUEST_TIMEOUT,
        )

    return AiohttpSession(timeout=REQUEST_TIMEOUT)


# Create Bot instance
bot = Bot(
    token=BOT_TOKEN,
    session=create_session(),
)

# Create Dispatcher
dp = Dispatcher()