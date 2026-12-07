"""
Caption formatter for watermark and auto-tag features.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from aiogram.types import MessageEntity

from config.settings import (
    AUTOTAG_CUSTOM_TAGS,
    AUTOTAG_ENABLED,
    WATERMARK_ENABLED,
    WATERMARK_TEXT,
)
from database.database import database
from utils.constants import MAX_CAPTION_LENGTH, MEDIA_TYPE_TAGS

_EXT_RE = re.compile(r"^[A-Za-z0-9]{1,10}$")


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _truncate_utf16(text: str, max_units: int) -> str:
    """Truncate text so its UTF-16 length does not exceed `max_units`."""

    if max_units <= 0:
        return ""
    if _utf16_len(text) <= max_units:
        return text

    units = 0
    out_chars: list[str] = []
    for ch in text:
        ch_units = len(ch.encode("utf-16-le")) // 2
        if units + ch_units > max_units:
            break
        out_chars.append(ch)
        units += ch_units
    return "".join(out_chars).rstrip()


def _clip_entities(
    entities: list[MessageEntity] | None,
    max_units: int,
) -> list[MessageEntity] | None:
    """Keep only entities that remain within `max_units` UTF-16 code units."""

    if not entities:
        return None

    clipped: list[MessageEntity] = []
    for entity in entities:
        if entity.offset >= max_units:
            continue
        remaining = max_units - entity.offset
        if entity.length <= remaining:
            clipped.append(entity)
        elif remaining > 0:
            clipped.append(entity.model_copy(update={"length": remaining}))

    return clipped or None


def normalize_custom_tags(raw_tags: str) -> list[str]:
    """Normalize space/comma-separated custom tags into valid #hashtags."""

    if not raw_tags.strip():
        return []

    tags: list[str] = []
    for token in re.split(r"[\s,]+", raw_tags.strip()):
        cleaned = token.strip()
        if not cleaned:
            continue
        if not cleaned.startswith("#"):
            cleaned = f"#{cleaned}"
        # Keep Telegram hashtag-safe characters
        body = re.sub(r"[^\w]", "", cleaned[1:])
        if body:
            tags.append(f"#{body}")
    return tags


def build_auto_tags(
    media_types: list[str],
    file_names: list[str | None],
    custom_tags_raw: str = "",
    existing_caption: str | None = None,
) -> list[str]:
    """
    Build deduplicated automatic hashtags for single media or an album.
    """

    candidates: list[str] = []

    if len(media_types) > 1:
        candidates.append(MEDIA_TYPE_TAGS["album"])

    for mtype in media_types:
        tag = MEDIA_TYPE_TAGS.get(mtype)
        if tag:
            candidates.append(tag)

    for fname in file_names:
        if not fname:
            continue
        ext = Path(fname).suffix.lstrip(".").upper()
        if ext and _EXT_RE.match(ext):
            candidates.append(f"#{ext}")

    candidates.extend(normalize_custom_tags(custom_tags_raw))

    existing_lower = (existing_caption or "").lower()
    seen: set[str] = set()
    result: list[str] = []

    for tag in candidates:
        lower = tag.lower()
        if lower in seen:
            continue
        if re.search(rf"(?<!\w){re.escape(lower)}(?!\w)", existing_lower):
            continue
        seen.add(lower)
        result.append(tag)

    return result


def render_watermark(
    template: str,
    source_title: str,
    media_type: str,
    file_name: str | None = None,
) -> str:
    """Render watermark text with safe placeholder substitution."""

    if not template.strip():
        return ""

    replacements = {
        "{source}": source_title,
        "{type}": media_type.replace("_", " ").title(),
        "{filename}": file_name or "",
    }
    rendered = template
    for key, value in replacements.items():
        rendered = rendered.replace(key, value)
    return rendered.strip()


def apply_caption_extras(
    caption: str | None,
    caption_entities: list[MessageEntity] | None,
    watermark: str = "",
    tags: list[str] | None = None,
) -> tuple[str | None, list[MessageEntity] | None]:
    """
    Append watermark and/or auto-tags to a caption while preserving
    original `caption_entities` and respecting Telegram's 1024-char limit.
    """

    extras: list[str] = []
    if watermark:
        extras.append(watermark)
    if tags:
        extras.append(" ".join(tags))

    if not extras:
        return caption, caption_entities

    suffix = "\n".join(extras)
    base = caption or ""

    if not base:
        final_caption = _truncate_utf16(suffix, MAX_CAPTION_LENGTH)
        return final_caption or None, None

    separator = "\n\n"
    suffix_units = _utf16_len(separator) + _utf16_len(suffix)
    max_base_units = MAX_CAPTION_LENGTH - suffix_units

    if max_base_units <= 0:
        final_caption = _truncate_utf16(suffix, MAX_CAPTION_LENGTH)
        return final_caption or None, None

    if _utf16_len(base) > max_base_units:
        ellipsis = "..."
        cut_units = max(0, max_base_units - _utf16_len(ellipsis))
        trimmed_base = _truncate_utf16(base, cut_units)
        clipped_entities = _clip_entities(caption_entities, _utf16_len(trimmed_base))
        final_caption = f"{trimmed_base}{ellipsis}{separator}{suffix}"
        return final_caption, clipped_entities

    return f"{base}{separator}{suffix}", caption_entities


async def get_caption_config() -> dict[str, Any]:
    """Fetch current watermark and auto-tag configuration from SQLite."""

    return {
        "watermark_enabled": await database.get_bool_setting(
            "watermark_enabled",
            WATERMARK_ENABLED,
        ),
        "watermark_text": await database.get_setting(
            "watermark_text",
            WATERMARK_TEXT,
        ),
        "autotag_enabled": await database.get_bool_setting(
            "autotag_enabled",
            AUTOTAG_ENABLED,
        ),
        "autotag_custom_tags": await database.get_setting(
            "autotag_custom_tags",
            AUTOTAG_CUSTOM_TAGS,
        ),
    }


async def format_single_caption(job: dict[str, Any]) -> tuple[str | None, list[MessageEntity] | None]:
    """Apply active watermark and auto-tags to a single media job."""

    cfg = await get_caption_config()
    caption = job.get("caption")
    entities = job.get("caption_entities")

    if job.get("media_type") == "video_note":
        return None, None

    watermark = ""
    if cfg["watermark_enabled"]:
        watermark = render_watermark(
            template=cfg["watermark_text"],
            source_title=job.get("source_title") or str(job.get("chat_id", "")),
            media_type=job.get("media_type", "media"),
            file_name=job.get("file_name"),
        )

    tags: list[str] = []
    if cfg["autotag_enabled"]:
        tags = build_auto_tags(
            media_types=[job.get("media_type", "")],
            file_names=[job.get("file_name")],
            custom_tags_raw=cfg["autotag_custom_tags"],
            existing_caption=caption,
        )

    return apply_caption_extras(caption, entities, watermark=watermark, tags=tags)


async def format_album_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Apply active watermark and auto-tags to the first captioned item in an album
    (or the first item if none carry a caption) so albums stay clean.
    """

    if not items:
        return items

    cfg = await get_caption_config()
    if not cfg["watermark_enabled"] and not cfg["autotag_enabled"]:
        return items

    target_index = 0
    for idx, item in enumerate(items):
        if item.get("caption"):
            target_index = idx
            break

    target = items[target_index]
    watermark = ""
    if cfg["watermark_enabled"]:
        watermark = render_watermark(
            template=cfg["watermark_text"],
            source_title=target.get("source_title") or str(target.get("chat_id", "")),
            media_type="album",
            file_name=target.get("file_name"),
        )

    tags: list[str] = []
    if cfg["autotag_enabled"]:
        tags = build_auto_tags(
            media_types=[item.get("media_type", "") for item in items],
            file_names=[item.get("file_name") for item in items],
            custom_tags_raw=cfg["autotag_custom_tags"],
            existing_caption=target.get("caption"),
        )

    new_caption, new_entities = apply_caption_extras(
        target.get("caption"),
        target.get("caption_entities"),
        watermark=watermark,
        tags=tags,
    )

    updated: list[dict[str, Any]] = []
    for idx, item in enumerate(items):
        if idx == target_index:
            updated.append(
                {
                    **item,
                    "caption": new_caption,
                    "caption_entities": new_entities,
                }
            )
        else:
            updated.append(item)

    return updated
