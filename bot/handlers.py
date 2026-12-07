"""
Media handlers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiogram import Router
from aiogram.types import Message

from database.database import database
from services.queue import media_queue

logger = logging.getLogger(__name__)

router = Router()

# Temporary storage for albums keyed by (chat_id, media_group_id)
_albums: dict[tuple[int, str], dict[str, Any]] = {}

ALBUM_COLLECT_DELAY = 1.2
ALBUM_MAX_WAIT = 5.0


def extract_media_info(message: Message) -> dict[str, Any] | None:
    """
    Extract normalized media metadata from a Telegram message.
    Returns None if the message does not contain supported media.
    """

    media_type: str | None = None
    file_id: str | None = None
    file_size: int | None = None
    file_name: str | None = None

    if message.photo:
        largest_photo = message.photo[-1]
        media_type = "photo"
        file_id = largest_photo.file_id
        file_size = largest_photo.file_size
    elif message.video:
        media_type = "video"
        file_id = message.video.file_id
        file_size = message.video.file_size
        file_name = message.video.file_name
    elif message.document:
        media_type = "document"
        file_id = message.document.file_id
        file_size = message.document.file_size
        file_name = message.document.file_name
    elif message.audio:
        media_type = "audio"
        file_id = message.audio.file_id
        file_size = message.audio.file_size
        file_name = message.audio.file_name
    elif message.voice:
        media_type = "voice"
        file_id = message.voice.file_id
        file_size = message.voice.file_size
    elif message.video_note:
        media_type = "video_note"
        file_id = message.video_note.file_id
        file_size = message.video_note.file_size
    elif message.animation:
        media_type = "animation"
        file_id = message.animation.file_id
        file_size = message.animation.file_size
        file_name = message.animation.file_name
    else:
        return None

    return {
        "chat_id": message.chat.id,
        "source_title": (
            message.chat.title
            or message.chat.full_name
            or str(message.chat.id)
        ),
        "message_id": message.message_id,
        "media_type": media_type,
        "file_id": file_id,
        "file_size": file_size,
        "file_name": file_name,
        "caption": message.caption,
        "caption_entities": message.caption_entities,
        "has_media_spoiler": bool(getattr(message, "has_media_spoiler", False)),
    }


async def _handle_incoming_media(message: Message) -> None:
    """
    Shared handler for both group messages and channel posts.
    """

    # Ignore messages sent by the bot itself to prevent mirror loops
    if (
        message.from_user is not None
        and message.bot is not None
        and message.from_user.id == message.bot.id
    ):
        return

    info = extract_media_info(message)
    if info is None:
        return

    # Skip chats with no configured destinations before queueing/downloading
    destinations = await database.get_destinations(message.chat.id)
    if not destinations:
        return

    if message.media_group_id:
        album_key = (message.chat.id, message.media_group_id)
        now = asyncio.get_running_loop().time()

        if album_key not in _albums:
            _albums[album_key] = {
                "items": [],
                "first_seen": now,
                "last_seen": now,
            }
            asyncio.create_task(process_album(album_key))

        _albums[album_key]["items"].append(info)
        _albums[album_key]["last_seen"] = now
        return

    job = {
        **info,
        "album": False,
    }
    await media_queue.add(job)


@router.message()
async def media_handler(message: Message) -> None:
    """Detect supported media in group/private messages."""
    await _handle_incoming_media(message)


@router.channel_post()
async def channel_media_handler(message: Message) -> None:
    """Detect supported media in channel posts."""
    await _handle_incoming_media(message)


async def process_album(album_key: tuple[int, str]) -> None:
    """
    Wait until all messages belonging to the same album arrive,
    then queue the album ordered by message_id.
    """

    loop = asyncio.get_running_loop()

    while album_key in _albums:
        entry = _albums[album_key]
        now = loop.time()
        since_last = now - entry["last_seen"]
        since_first = now - entry["first_seen"]

        if since_last >= ALBUM_COLLECT_DELAY or since_first >= ALBUM_MAX_WAIT:
            break

        await asyncio.sleep(min(0.25, ALBUM_COLLECT_DELAY - since_last))

    entry = _albums.pop(album_key, None)
    if not entry or not entry["items"]:
        return

    items = sorted(entry["items"], key=lambda item: item["message_id"])

    await media_queue.add(
        {
            "album": True,
            "media_type": "album",
            "chat_id": items[0]["chat_id"],
            "items": items,
        }
    )

    logger.info(
        "Queued Album (%s items) from chat %s",
        len(items),
        items[0]["chat_id"],
    )
