"""
Media processor.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from bot.client import bot
from config.settings import MIRROR_MODE
from database.database import database
from services.caption_formatter import format_album_items, format_single_caption
from services.downloader import can_reupload_file, download_media
from services.uploader import upload_album, upload_media

logger = logging.getLogger(__name__)


def _unlink_quietly(path: Path | None) -> None:
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
    except Exception:
        logger.exception("Unable to delete temporary file: %s", path)


async def process_media(job: dict[str, Any]) -> None:
    """
    Process queued media (single item or album).
    """

    if job.get("album"):
        await process_album(job)
        return

    destinations = await database.get_destinations(job["chat_id"])
    if not destinations:
        logger.info("No destination configured for chat %s.", job["chat_id"])
        return

    caption, caption_entities = await format_single_caption(job)
    remaining_destinations = list(destinations)

    # 1. Server-side file_id mirroring (supports up to 2GB/4GB with zero download)
    if MIRROR_MODE in {"auto", "direct"}:
        failed_destinations: list[int] = []
        for destination in remaining_destinations:
            ok = await upload_media(
                bot=bot,
                destination_chat=destination,
                media_type=job["media_type"],
                media=job["file_id"],
                caption=caption,
                caption_entities=caption_entities,
                has_media_spoiler=bool(job.get("has_media_spoiler", False)),
                file_name=job.get("file_name"),
            )
            if not ok:
                failed_destinations.append(destination)

        remaining_destinations = failed_destinations

    if not remaining_destinations or MIRROR_MODE == "direct":
        return

    # 2. Fallback / re-upload mode (download once, upload to remaining destinations)
    allowed, reason = can_reupload_file(job.get("file_size"))
    if not allowed:
        logger.warning(
            "Cannot fall back to physical download for message %s: %s",
            job["message_id"],
            reason,
        )
        return

    file_path = await download_media(
        bot=bot,
        file_id=job["file_id"],
        message_id=job["message_id"],
        chat_id=job["chat_id"],
        file_size=job.get("file_size"),
        file_name=job.get("file_name"),
    )
    if file_path is None:
        return

    try:
        for destination in remaining_destinations:
            await upload_media(
                bot=bot,
                destination_chat=destination,
                media_type=job["media_type"],
                media=file_path,
                caption=caption,
                caption_entities=caption_entities,
                has_media_spoiler=bool(job.get("has_media_spoiler", False)),
                file_name=job.get("file_name"),
            )
    finally:
        _unlink_quietly(file_path)


async def process_album(job: dict[str, Any]) -> None:
    """
    Mirror an album (media group) using file_id first, with optional download fallback.
    """

    raw_items: list[dict[str, Any]] = job["items"]
    if not raw_items:
        return

    source_chat_id = raw_items[0]["chat_id"]
    destinations = await database.get_destinations(source_chat_id)
    if not destinations:
        logger.info("No destination configured for chat %s.", source_chat_id)
        return

    items = await format_album_items(raw_items)
    remaining_destinations = list(destinations)

    # 1. Server-side file_id album mirroring
    if MIRROR_MODE in {"auto", "direct"}:
        failed_destinations: list[int] = []
        for destination in remaining_destinations:
            ok = await upload_album(
                bot=bot,
                destination_chat=destination,
                items=items,
                use_file_id=True,
            )
            if not ok:
                failed_destinations.append(destination)

        remaining_destinations = failed_destinations

    if not remaining_destinations or MIRROR_MODE == "direct":
        return

    # 2. Fallback / re-upload mode
    downloaded_items: list[dict[str, Any]] = []
    try:
        for item in items:
            file_path = await download_media(
                bot=bot,
                file_id=item["file_id"],
                message_id=item["message_id"],
                chat_id=item["chat_id"],
                file_size=item.get("file_size"),
                file_name=item.get("file_name"),
            )
            if file_path is None:
                continue

            downloaded_items.append(
                {
                    **item,
                    "file_path": file_path,
                }
            )

        if not downloaded_items:
            return

        for destination in remaining_destinations:
            await upload_album(
                bot=bot,
                destination_chat=destination,
                items=downloaded_items,
                use_file_id=False,
            )
    finally:
        for media in downloaded_items:
            _unlink_quietly(media.get("file_path"))
