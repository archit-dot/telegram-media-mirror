"""
Rate limiter service.
"""

from __future__ import annotations

import asyncio
import logging

from config.settings import RATE_LIMIT_PER_MINUTE

logger = logging.getLogger(__name__)


class RateLimiter:
    """
    Controls upload pacing based on RATE_LIMIT_PER_MINUTE.
    """

    def __init__(self) -> None:
        self.delay = (
            60.0 / RATE_LIMIT_PER_MINUTE
            if RATE_LIMIT_PER_MINUTE > 0
            else 0.0
        )
        self._lock = asyncio.Lock()
        self._last_call = 0.0

        logger.info(
            "Rate limiter: %.2f sec/upload",
            self.delay,
        )

    async def wait(self) -> None:
        if self.delay <= 0:
            return

        async with self._lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            elapsed = now - self._last_call
            if self._last_call > 0 and elapsed < self.delay:
                await asyncio.sleep(self.delay - elapsed)
            self._last_call = loop.time()


rate_limiter = RateLimiter()
