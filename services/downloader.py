"""
Media downloader service.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from aiogram import Bot

from config.settings import (
    DOWNLOAD_DIR,
    LOCAL_BOT_API_IS_LOCAL,
    LOCAL_BOT_API_URL,
)
from services.retry import run_with_retry
from utils.constants import (
    BOT_API_MAX_DOWNLOAD_BYTES,
    BOT_API_MAX_UPLOAD_BYTES,
    LOCAL_API_MAX_BYTES,
)

logger = logging.getLogger(__name__)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def get_transfer_limits() -> tuple[int, int]:
    """
    Return (max_download_bytes, max_upload_bytes) for the active Bot API server.
    """

    if LOCAL_BOT_API_URL:
        return LOCAL_API_MAX_BYTES, LOCAL_API_MAX_BYTES
    return BOT_API_MAX_DOWNLOAD_BYTES, BOT_API_MAX_UPLOAD_BYTES


def can_reupload_file(file_size: int | None) -> tuple[bool, str | None]:
    """
    Check whether a file of `file_size` bytes can be physically downloaded
    and re-uploaded with the active Bot API server configuration.
    """

    if file_size is None:
        return True, None

    max_download, max_upload = get_transfer_limits()
    max_transfer = min(max_download, max_upload)

    if file_size > max_transfer:
        size_mb = file_size / (1024 * 1024)
        limit_mb = max_transfer / (1024 * 1024)
        reason = (
            f"File size ({size_mb:.1f} MB) exceeds the active Bot API physical "
            f"transfer limit ({limit_mb:.0f} MB)."
        )
        return False, reason

    return True, None


def _build_destination_path(
    chat_id: int,
    message_id: int,
    telegram_file_path: str | None,
    original_name: str | None = None,
) -> Path:
    """Build a collision-free local filename preserving the original name/extension."""

    if original_name:
        safe_name = _SAFE_NAME_RE.sub("_", Path(original_name).name).strip("._")
        if safe_name:
            return DOWNLOAD_DIR / f"{chat_id}_{message_id}_{safe_name}"

    extension = Path(telegram_file_path or "").suffix
    return DOWNLOAD_DIR / f"{chat_id}_{message_id}{extension}"


async def download_media(
    bot: Bot,
    file_id: str,
    message_id: int,
    chat_id: int = 0,
    file_size: int | None = None,
    file_name: str | None = None,
) -> Path | None:
    """
    Download media from Telegram if within the active Bot API size limit.

    Returns:
        Path to downloaded file or None.
    """

    allowed, reason = can_reupload_file(file_size)
    if not allowed:
        logger.warning("Skipping physical download: %s", reason)
        return None

    try:
        telegram_file = await run_with_retry(bot.get_file, file_id)
        if not telegram_file.file_path:
            logger.error("Telegram returned empty file_path for file_id=%s", file_id)
            return None

        destination = _build_destination_path(
            chat_id=chat_id,
            message_id=message_id,
            telegram_file_path=telegram_file.file_path,
            original_name=file_name,
        )

        # When running telegram-bot-api with --local, file_path is already on disk
        if LOCAL_BOT_API_URL and LOCAL_BOT_API_IS_LOCAL:
            local_source = Path(telegram_file.file_path)
            if local_source.is_file():
                shutil.copy2(local_source, destination)
                logger.info("Copied from local Bot API -> %s", destination)
                return destination

        await run_with_retry(
            bot.download_file,
            telegram_file.file_path,
            destination=destination,
        )

        logger.info("Downloaded -> %s", destination)
        return destination

    except Exception:
        logger.exception("Download failed for message_id=%s.", message_id)
        return None
