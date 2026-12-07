"""
Retry service for Telegram API operations.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)

from config.settings import MAX_RETRIES

logger = logging.getLogger(__name__)

NON_RETRYABLE_ERRORS = (
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramForbiddenError,
    TelegramNotFound,
    TelegramUnauthorizedError,
)

MAX_FLOOD_WAITS = 5


async def run_with_retry(
    operation: Callable[..., Awaitable[Any]],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """
    Execute an async Telegram API operation with retry and FloodWait support.
    Permanent client errors fail immediately without wasting retries.
    """

    attempt = 0
    flood_waits = 0
    max_attempts = max(1, MAX_RETRIES)

    while True:
        try:
            return await operation(*args, **kwargs)

        except TelegramRetryAfter as error:
            flood_waits += 1
            wait_time = float(error.retry_after) + 0.5
            logger.warning(
                "FloodWait detected (%s/%s). Sleeping %.2f seconds.",
                flood_waits,
                MAX_FLOOD_WAITS,
                wait_time,
            )
            if flood_waits >= MAX_FLOOD_WAITS:
                raise
            await asyncio.sleep(wait_time)

        except NON_RETRYABLE_ERRORS as error:
            logger.error("Non-retryable Telegram error: %s", error)
            raise

        except Exception as error:
            attempt += 1
            logger.warning(
                "Retry %s/%s: %s",
                attempt,
                max_attempts,
                error,
            )
            if attempt >= max_attempts:
                logger.exception("Maximum retries reached.")
                raise
            await asyncio.sleep(min(2 ** attempt, 16))
