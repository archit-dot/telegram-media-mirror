"""
Bot command handlers.
"""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from config.settings import LOCAL_BOT_API_URL, MIRROR_MODE, OWNER_ID
from database.database import database
from services.caption_formatter import get_caption_config, normalize_custom_tags
from services.queue import media_queue
from utils.helpers import pending_links, pending_unlinks

router = Router()


def is_owner(message: Message) -> bool:
    """
    Returns True if the sender is the bot owner.
    """

    return (
        message.from_user is not None
        and message.from_user.id == OWNER_ID
    )


async def _resolve_chat_name(message: Message, chat_id: int) -> str:
    """Resolve a human-readable chat name for groups, channels, or private chats."""

    try:
        chat = await message.bot.get_chat(chat_id)
        return chat.title or chat.full_name or str(chat_id)
    except Exception:
        return str(chat_id)


async def _create_mirror(
    message: Message,
    source: int,
    destination: int,
) -> None:
    """Validate permissions and create a mirror mapping."""

    if source == destination:
        await message.answer("❌ Source and destination cannot be the same.")
        return

    try:
        bot_user = await message.bot.get_me()
        await message.bot.get_chat_member(source, bot_user.id)
        await message.bot.get_chat_member(destination, bot_user.id)
    except Exception:
        await message.answer(
            "❌ Unable to verify bot membership/permissions in both chats."
        )
        return

    success = await database.add_mirror(source, destination)
    if success:
        source_name = await _resolve_chat_name(message, source)
        destination_name = await _resolve_chat_name(message, destination)
        await message.answer(
            f"✅ Mirror Created\n\n"
            f"📥 {source_name}\n"
            f"⬇️\n"
            f"📤 {destination_name}"
        )
    else:
        await message.answer("Mirror already exists.")


# ==========================================================
# START
# ==========================================================

@router.message(Command("start"))
async def start_command(message: Message) -> None:
    await message.answer("✅ Telegram Media Mirror is running.")


# ==========================================================
# HELP
# ==========================================================

@router.message(Command("help"))
async def help_command(message: Message) -> None:
    text = (
        "📖 Available Commands\n\n"
        "/start\n"
        "/help\n\n"
        "/status\n"
        "/list\n\n"
        "/link  (or /link <source_id> <destination_id>)\n"
        "/finishlink\n\n"
        "/unlink  (or /unlink <source_id> <destination_id>)\n"
        "/finishunlink\n\n"
        "/watermark [on|off|<text>]\n"
        "/autotag [on|off|clear|<tags>]"
    )
    await message.answer(text)


# ==========================================================
# STATUS
# ==========================================================

@router.message(Command("status"))
async def status_command(message: Message) -> None:
    if not is_owner(message):
        return

    mirror_count = await database.count_mirrors()
    cfg = await get_caption_config()
    api_mode = (
        "Local Bot API (up to 2 GB re-upload)"
        if LOCAL_BOT_API_URL
        else "Standard Bot API (Direct up to 2-4 GB / Re-upload 20 MB)"
    )

    wm_status = "ON" if cfg["watermark_enabled"] else "OFF"
    wm_text = cfg["watermark_text"] or "(empty)"
    tag_status = "ON" if cfg["autotag_enabled"] else "OFF"
    custom_tags = cfg["autotag_custom_tags"] or "(smart tags only)"

    text = (
        "🤖 Telegram Media Mirror\n\n"
        "🟢 Status      : Online\n"
        f"📦 Mirrors     : {mirror_count}\n"
        f"📬 Queue Size  : {media_queue.size()}\n"
        f"⚙️ Mirror Mode : {MIRROR_MODE}\n"
        f"🌐 API Mode    : {api_mode}\n"
        f"🏷 Watermark   : {wm_status} ({wm_text})\n"
        f"#️⃣ Auto-Tag    : {tag_status} ({custom_tags})\n"
        "🗄 Database    : Connected"
    )
    await message.answer(text)


# ==========================================================
# LIST
# ==========================================================

@router.message(Command("list"))
async def list_command(message: Message) -> None:
    if not is_owner(message):
        return

    mirrors = await database.list_mirrors()
    if not mirrors:
        await message.answer("No mirrors configured.")
        return

    text = "📋 Configured Mirrors\n\n"
    for index, (source_id, destination_id) in enumerate(mirrors, start=1):
        source_name = await _resolve_chat_name(message, source_id)
        destination_name = await _resolve_chat_name(message, destination_id)
        text += (
            f"{index}.\n"
            f"📥 Source      : {source_name} ({source_id})\n"
            f"📤 Destination : {destination_name} ({destination_id})\n\n"
        )

    await message.answer(text)


# ==========================================================
# WATERMARK
# ==========================================================

@router.message(Command("watermark"))
async def watermark_command(
    message: Message,
    command: CommandObject,
) -> None:
    if not is_owner(message):
        return

    args = (command.args or "").strip()

    if not args:
        cfg = await get_caption_config()
        state = "ON" if cfg["watermark_enabled"] else "OFF"
        await message.answer(
            f"🏷 Watermark Status: {state}\n"
            f"Text: {cfg['watermark_text'] or '(empty)'}\n\n"
            "Usage:\n"
            "/watermark on\n"
            "/watermark off\n"
            "/watermark @YourChannel\n"
            "Placeholders: {source}, {type}, {filename}"
        )
        return

    lowered = args.lower()
    if lowered in {"on", "enable", "true", "1"}:
        await database.set_bool_setting("watermark_enabled", True)
        cfg = await get_caption_config()
        await message.answer(
            f"✅ Watermark enabled.\nText: {cfg['watermark_text'] or '(empty)'}"
        )
        return

    if lowered in {"off", "disable", "false", "0"}:
        await database.set_bool_setting("watermark_enabled", False)
        await message.answer("✅ Watermark disabled.")
        return

    await database.set_setting("watermark_text", args)
    await database.set_bool_setting("watermark_enabled", True)
    await message.answer(f"✅ Watermark updated and enabled:\n{args}")


# ==========================================================
# AUTO-TAG
# ==========================================================

@router.message(Command("autotag"))
async def autotag_command(
    message: Message,
    command: CommandObject,
) -> None:
    if not is_owner(message):
        return

    args = (command.args or "").strip()

    if not args:
        cfg = await get_caption_config()
        state = "ON" if cfg["autotag_enabled"] else "OFF"
        await message.answer(
            f"#️⃣ Auto-Tag Status: {state}\n"
            f"Custom Tags: {cfg['autotag_custom_tags'] or '(none)'}\n\n"
            "Automatically adds smart tags (#Photo, #Video, #PDF, etc.)\n"
            "Usage:\n"
            "/autotag on\n"
            "/autotag off\n"
            "/autotag #Archive #HD   (sets extra custom tags & enables)\n"
            "/autotag clear          (removes extra custom tags)"
        )
        return

    lowered = args.lower()
    if lowered in {"on", "enable", "true", "1"}:
        await database.set_bool_setting("autotag_enabled", True)
        await message.answer("✅ Auto-Tag enabled.")
        return

    if lowered in {"off", "disable", "false", "0"}:
        await database.set_bool_setting("autotag_enabled", False)
        await message.answer("✅ Auto-Tag disabled.")
        return

    if lowered == "clear":
        await database.set_setting("autotag_custom_tags", "")
        await message.answer("✅ Custom tags cleared. Smart media tags remain active when enabled.")
        return

    normalized = normalize_custom_tags(args)
    if not normalized:
        await message.answer("❌ No valid tags found. Example: /autotag #Archive #HD")
        return

    tags_str = " ".join(normalized)
    await database.set_setting("autotag_custom_tags", tags_str)
    await database.set_bool_setting("autotag_enabled", True)
    await message.answer(f"✅ Auto-Tag enabled with custom tags:\n{tags_str}")


# ==========================================================
# LINK
# ==========================================================

@router.message(Command("link"))
async def link_command(
    message: Message,
    command: CommandObject,
) -> None:
    if not is_owner(message):
        return

    if command.args:
        parts = command.args.split()
        if len(parts) != 2:
            await message.answer("Usage: /link <source_id> <destination_id>")
            return
        try:
            source_id = int(parts[0])
            destination_id = int(parts[1])
        except ValueError:
            await message.answer("❌ Chat IDs must be integers.")
            return

        await _create_mirror(message, source_id, destination_id)
        return

    pending_links[OWNER_ID] = message.chat.id
    await message.answer(
        "✅ Source group selected.\n\n"
        "Now go to the destination group and run /finishlink."
    )


@router.message(Command("finishlink"))
async def finish_link_command(message: Message) -> None:
    if not is_owner(message):
        return

    if OWNER_ID not in pending_links:
        await message.answer("❌ Run /link in the source group first.")
        return

    source = pending_links.pop(OWNER_ID)
    destination = message.chat.id
    await _create_mirror(message, source, destination)


# ==========================================================
# UNLINK
# ==========================================================

@router.message(Command("unlink"))
async def unlink_command(
    message: Message,
    command: CommandObject,
) -> None:
    if not is_owner(message):
        return

    if command.args:
        parts = command.args.split()
        if len(parts) != 2:
            await message.answer("Usage: /unlink <source_id> <destination_id>")
            return
        try:
            source_id = int(parts[0])
            destination_id = int(parts[1])
        except ValueError:
            await message.answer("❌ Chat IDs must be integers.")
            return

        success = await database.remove_mirror(source_id, destination_id)
        await message.answer(
            "✅ Mirror removed successfully."
            if success
            else "Mirror not found."
        )
        return

    pending_unlinks[OWNER_ID] = message.chat.id
    await message.answer(
        "✅ Source selected.\n\n"
        "Now go to the destination group and run /finishunlink."
    )


@router.message(Command("finishunlink"))
async def finish_unlink_command(message: Message) -> None:
    if not is_owner(message):
        return

    if OWNER_ID not in pending_unlinks:
        await message.answer("❌ Run /unlink in the source group first.")
        return

    source = pending_unlinks.pop(OWNER_ID)
    destination = message.chat.id

    success = await database.remove_mirror(source, destination)
    await message.answer(
        "✅ Mirror removed successfully."
        if success
        else "Mirror not found."
    )
