"""
Media uploader service.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.types import (
    FSInputFile,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    MessageEntity,
)

from services.rate_limiter import rate_limiter
from services.retry import run_with_retry
from utils.constants import MAX_MEDIA_GROUP_SIZE

logger = logging.getLogger(__name__)

# Mapping from internal media_type to (Bot method name, media kwarg, supports_caption, supports_spoiler)
_SEND_DISPATCH: dict[str, tuple[str, str, bool, bool]] = {
    "photo": ("send_photo", "photo", True, True),
    "video": ("send_video", "video", True, True),
    "document": ("send_document", "document", True, False),
    "audio": ("send_audio", "audio", True, False),
    "voice": ("send_voice", "voice", True, False),
    "video_note": ("send_video_note", "video_note", False, False),
    "animation": ("send_animation", "animation", True, True),
}

_INPUT_MEDIA_MAP: dict[str, tuple[type[Any], bool]] = {
    "photo": (InputMediaPhoto, True),
    "video": (InputMediaVideo, True),
    "document": (InputMediaDocument, False),
    "audio": (InputMediaAudio, False),
}


def _to_input_media(
    media: str | Path,
    file_name: str | None = None,
) -> str | FSInputFile:
    """Convert a Path to FSInputFile, or pass a Telegram file_id string directly."""

    if isinstance(media, Path):
        return FSInputFile(str(media), filename=file_name)
    return media


async def upload_media(
    bot: Bot,
    destination_chat: int,
    media_type: str,
    media: str | Path,
    caption: str | None = None,
    caption_entities: list[MessageEntity] | None = None,
    has_media_spoiler: bool = False,
    file_name: str | None = None,
) -> bool:
    """
    Upload or mirror a single media item using either a Telegram file_id (str)
    or a local file (Path).
    """

    spec = _SEND_DISPATCH.get(media_type)
    if spec is None:
        logger.warning("Unsupported media type: %s", media_type)
        return False

    method_name, field_name, supports_caption, supports_spoiler = spec
    send_method = getattr(bot, method_name)

    kwargs: dict[str, Any] = {
        "chat_id": destination_chat,
        field_name: _to_input_media(media, file_name=file_name),
    }

    if supports_caption and caption is not None:
        kwargs["caption"] = caption
        if caption_entities:
            kwargs["caption_entities"] = caption_entities

    if supports_spoiler and has_media_spoiler:
        kwargs["has_spoiler"] = True

    try:
        await rate_limiter.wait()
        await run_with_retry(send_method, **kwargs)

        mode_label = "file_id" if isinstance(media, str) else "file"
        logger.info(
            "Uploaded %s (%s) -> %s",
            media_type,
            mode_label,
            destination_chat,
        )
        return True

    except Exception:
        logger.exception(
            "Failed to upload %s -> %s.",
            media_type,
            destination_chat,
        )
        return False


def _album_group_key(media_type: str) -> str:
    """
    Telegram allows photo+video in one media group, whereas document and audio
    must each be sent in separate media groups.
    """

    if media_type in {"photo", "video"}:
        return "visual"
    return media_type


def _partition_album_items(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """
    Split album items into Telegram-compatible media group chunks (<= 10 items each).
    """

    chunks: list[list[dict[str, Any]]] = []
    current_chunk: list[dict[str, Any]] = []
    current_key: str | None = None

    for item in items:
        media_type = item["media_type"]
        if media_type not in _INPUT_MEDIA_MAP:
            logger.warning("Skipping unsupported album media: %s", media_type)
            continue

        group_key = _album_group_key(media_type)
        if (
            current_chunk
            and (
                group_key != current_key
                or len(current_chunk) >= MAX_MEDIA_GROUP_SIZE
            )
        ):
            chunks.append(current_chunk)
            current_chunk = []

        current_chunk.append(item)
        current_key = group_key

    if current_chunk:
        chunks.append(current_chunk)

    return chunks


async def upload_album(
    bot: Bot,
    destination_chat: int,
    items: list[dict[str, Any]],
    use_file_id: bool = True,
) -> bool:
    """
    Upload or mirror a Telegram media album.
    When `use_file_id=True`, uses each item's `file_id` directly (zero download).
    When `use_file_id=False`, uploads from each item's `file_path`.
    """

    chunks = _partition_album_items(items)
    if not chunks:
        logger.warning("Album contains no supported media.")
        return False

    all_ok = True

    for chunk in chunks:
        # Telegram send_media_group requires 2-10 items; single items use upload_media
        if len(chunk) == 1:
            single = chunk[0]
            media_ref: str | Path = (
                single["file_id"] if use_file_id else single["file_path"]
            )
            ok = await upload_media(
                bot=bot,
                destination_chat=destination_chat,
                media_type=single["media_type"],
                media=media_ref,
                caption=single.get("caption"),
                caption_entities=single.get("caption_entities"),
                has_media_spoiler=bool(single.get("has_media_spoiler", False)),
                file_name=single.get("file_name"),
            )
            if not ok:
                all_ok = False
            continue

        media_group = []
        for item in chunk:
            media_cls, supports_spoiler = _INPUT_MEDIA_MAP[item["media_type"]]
            media_ref = (
                item["file_id"] if use_file_id else item["file_path"]
            )

            item_kwargs: dict[str, Any] = {
                "media": _to_input_media(media_ref, file_name=item.get("file_name")),
                "caption": item.get("caption"),
            }
            if item.get("caption_entities"):
                item_kwargs["caption_entities"] = item["caption_entities"]
            if supports_spoiler and item.get("has_media_spoiler"):
                item_kwargs["has_spoiler"] = True

            media_group.append(media_cls(**item_kwargs))

        try:
            await rate_limiter.wait()
            await run_with_retry(
                bot.send_media_group,
                chat_id=destination_chat,
                media=media_group,
            )
            logger.info(
                "Album uploaded (%s items, %s) -> %s",
                len(media_group),
                "file_id" if use_file_id else "file",
                destination_chat,
            )
        except Exception:
            logger.exception(
                "Failed to upload album chunk -> %s.",
                destination_chat,
            )
            all_ok = False

    return all_ok
