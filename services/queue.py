"""
Media processing queue.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from services.processor import process_media
from utils.constants import MAX_QUEUE_SIZE

logger = logging.getLogger(__name__)


class MediaQueue:
    """
    Queue used to process media sequentially.
    """

    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(
            maxsize=MAX_QUEUE_SIZE
        )

    async def add(self, job: dict[str, Any]) -> None:
        await self.queue.put(job)

        job_label = job.get(
            "media_type",
            "album" if job.get("album") else "media",
        )
        logger.info(
            "Queued %s | Queue Size: %s",
            job_label,
            self.queue.qsize(),
        )

    async def worker(self) -> None:
        logger.info("Queue worker started.")

        while True:
            try:
                job = await self.queue.get()
            except asyncio.CancelledError:
                logger.info("Queue worker stopping.")
                break

            try:
                await process_media(job)
            except asyncio.CancelledError:
                logger.info("Queue worker cancelled during job.")
                break
            except Exception:
                logger.exception("Error while processing job.")
            finally:
                self.queue.task_done()

    def size(self) -> int:
        return self.queue.qsize()


media_queue = MediaQueue()
