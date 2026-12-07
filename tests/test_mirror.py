"""
Unit tests for Telegram Media Mirror (large files, albums, retries, watermark, auto-tag).
"""

from __future__ import annotations

import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure project root is importable
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Ensure BOT_TOKEN is set before bot.client imports
os.environ.setdefault("BOT_TOKEN", "123456:TEST_TOKEN_FOR_UNIT_TESTS")
os.environ.setdefault("OWNER_ID", "999999")

# Provide lightweight stub if aiosqlite is not installed in test env
if "aiosqlite" not in sys.modules:
    aiosqlite_stub = types.ModuleType("aiosqlite")
    aiosqlite_stub.IntegrityError = Exception
    aiosqlite_stub.connect = MagicMock()
    sys.modules["aiosqlite"] = aiosqlite_stub

from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.filters import CommandObject
from aiogram.methods import SendPhoto, SendVideo
from aiogram.types import MessageEntity

from bot.commands import autotag_command, watermark_command
from services.caption_formatter import (
    apply_caption_extras,
    build_auto_tags,
    format_album_items,
    format_single_caption,
    normalize_custom_tags,
    render_watermark,
)
from services.downloader import _build_destination_path, can_reupload_file
from services.processor import process_media
from services.queue import MediaQueue
from services.retry import run_with_retry
from services.uploader import _partition_album_items, upload_album


class LargeFileAndMirrorTests(unittest.IsolatedAsyncioTestCase):
    def test_can_reupload_file_standard_vs_local_api(self) -> None:
        with patch("services.downloader.LOCAL_BOT_API_URL", ""):
            ok_small, reason_small = can_reupload_file(15 * 1024 * 1024)
            self.assertTrue(ok_small)
            self.assertIsNone(reason_small)

            ok_large, reason_large = can_reupload_file(50 * 1024 * 1024)
            self.assertFalse(ok_large)
            self.assertIn("20 MB", reason_large or "")

        with patch("services.downloader.LOCAL_BOT_API_URL", "http://localhost:8081"):
            ok_1500mb, _ = can_reupload_file(1500 * 1024 * 1024)
            self.assertTrue(ok_1500mb)

            ok_2500mb, reason_2500mb = can_reupload_file(2500 * 1024 * 1024)
            self.assertFalse(ok_2500mb)
            self.assertIn("2000 MB", reason_2500mb or "")

    def test_collision_free_destination_path(self) -> None:
        p1 = _build_destination_path(-1001, 10, "documents/file.bin", "Movie 1080p.mkv")
        p2 = _build_destination_path(-1002, 10, "documents/file.bin", "Movie 1080p.mkv")
        self.assertNotEqual(p1, p2)
        self.assertTrue(p1.name.startswith("-1001_10_Movie_1080p.mkv"))

    async def test_large_file_mirrors_directly_via_file_id(self) -> None:
        mock_bot = MagicMock()
        mock_bot.send_video = AsyncMock()
        mock_bot.get_file = AsyncMock()

        job = {
            "chat_id": -100111,
            "source_title": "Movies Source",
            "message_id": 42,
            "media_type": "video",
            "file_id": "BAACAgIAAxkBAAIBig_1500MB_FILE_ID",
            "file_size": 1500 * 1024 * 1024,
            "file_name": "big_video.mp4",
            "caption": "1.5 GB video",
            "caption_entities": None,
            "has_media_spoiler": True,
            "album": False,
        }

        disabled_cfg = {
            "watermark_enabled": False,
            "watermark_text": "",
            "autotag_enabled": False,
            "autotag_custom_tags": "",
        }

        with (
            patch("services.processor.bot", mock_bot),
            patch("services.processor.MIRROR_MODE", "auto"),
            patch("services.processor.database.get_destinations", AsyncMock(return_value=[-100222])),
            patch("services.caption_formatter.get_caption_config", AsyncMock(return_value=disabled_cfg)),
            patch("services.uploader.rate_limiter.wait", AsyncMock()),
        ):
            await process_media(job)

        mock_bot.get_file.assert_not_awaited()
        mock_bot.send_video.assert_awaited_once_with(
            chat_id=-100222,
            video="BAACAgIAAxkBAAIBig_1500MB_FILE_ID",
            caption="1.5 GB video",
            has_spoiler=True,
        )

    async def test_large_file_with_watermark_and_autotag_enabled(self) -> None:
        mock_bot = MagicMock()
        mock_bot.send_video = AsyncMock()

        job = {
            "chat_id": -100111,
            "source_title": "Anime Group",
            "message_id": 44,
            "media_type": "video",
            "file_id": "BAACAgIAAxk_BIG_MKV",
            "file_size": 1800 * 1024 * 1024,
            "file_name": "Episode_01.mkv",
            "caption": "Episode 1",
            "caption_entities": [MessageEntity(type="bold", offset=0, length=9)],
            "has_media_spoiler": False,
            "album": False,
        }

        enabled_cfg = {
            "watermark_enabled": True,
            "watermark_text": "Mirrored from {source}",
            "autotag_enabled": True,
            "autotag_custom_tags": "#Anime",
        }

        with (
            patch("services.processor.bot", mock_bot),
            patch("services.processor.MIRROR_MODE", "auto"),
            patch("services.processor.database.get_destinations", AsyncMock(return_value=[-100222])),
            patch("services.caption_formatter.get_caption_config", AsyncMock(return_value=enabled_cfg)),
            patch("services.uploader.rate_limiter.wait", AsyncMock()),
        ):
            await process_media(job)

        kwargs = mock_bot.send_video.call_args.kwargs
        self.assertEqual(
            kwargs["caption"],
            "Episode 1\n\nMirrored from Anime Group\n#Video #MKV #Anime",
        )
        self.assertEqual(len(kwargs["caption_entities"]), 1)

    async def test_auto_mode_falls_back_to_download_on_small_file_failure(self) -> None:
        mock_bot = MagicMock()
        mock_bot.send_document = AsyncMock(side_effect=[RuntimeError("protected"), MagicMock()])
        tmp_path = PROJECT_ROOT / "downloads" / "test_fallback.pdf"
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_bytes(b"%PDF-1.4 test")

        job = {
            "chat_id": -100111,
            "message_id": 43,
            "media_type": "document",
            "file_id": "BQACAgIAAxk_DOC_ID",
            "file_size": 1024,
            "file_name": "test.pdf",
            "caption": "doc",
            "caption_entities": None,
            "has_media_spoiler": False,
            "album": False,
        }

        disabled_cfg = {
            "watermark_enabled": False,
            "watermark_text": "",
            "autotag_enabled": False,
            "autotag_custom_tags": "",
        }

        with (
            patch("services.processor.bot", mock_bot),
            patch("services.processor.MIRROR_MODE", "auto"),
            patch("services.processor.database.get_destinations", AsyncMock(return_value=[-100222])),
            patch("services.processor.download_media", AsyncMock(return_value=tmp_path)),
            patch("services.caption_formatter.get_caption_config", AsyncMock(return_value=disabled_cfg)),
            patch("services.uploader.rate_limiter.wait", AsyncMock()),
            patch("services.retry.MAX_RETRIES", 1),
        ):
            await process_media(job)

        self.assertEqual(mock_bot.send_document.await_count, 2)
        self.assertFalse(tmp_path.exists())

    async def test_queue_accepts_album_without_keyerror(self) -> None:
        q = MediaQueue()
        await q.add({"album": True, "items": [{"media_type": "photo"}]})
        self.assertEqual(q.size(), 1)

    def test_album_partitioning_separates_incompatible_types(self) -> None:
        items = [
            {"media_type": "photo", "file_id": "p1"},
            {"media_type": "video", "file_id": "v1"},
            {"media_type": "document", "file_id": "d1"},
            {"media_type": "document", "file_id": "d2"},
        ]
        chunks = _partition_album_items(items)
        self.assertEqual(len(chunks), 2)
        self.assertEqual([i["file_id"] for i in chunks[0]], ["p1", "v1"])
        self.assertEqual([i["file_id"] for i in chunks[1]], ["d1", "d2"])

    async def test_upload_album_preserves_all_captions_and_single_chunk_uses_send_photo(self) -> None:
        mock_bot = MagicMock()
        mock_bot.send_media_group = AsyncMock()
        mock_bot.send_photo = AsyncMock()

        items = [
            {"media_type": "photo", "file_id": "p1", "caption": "first"},
            {"media_type": "photo", "file_id": "p2", "caption": "second"},
        ]
        with patch("services.uploader.rate_limiter.wait", AsyncMock()):
            ok = await upload_album(mock_bot, -100222, items, use_file_id=True)

        self.assertTrue(ok)
        mock_bot.send_media_group.assert_awaited_once()
        sent_media = mock_bot.send_media_group.call_args.kwargs["media"]
        self.assertEqual(sent_media[0].caption, "first")
        self.assertEqual(sent_media[1].caption, "second")

        with patch("services.uploader.rate_limiter.wait", AsyncMock()):
            ok_single = await upload_album(mock_bot, -100222, [items[0]], use_file_id=True)
        self.assertTrue(ok_single)
        mock_bot.send_photo.assert_awaited_once()

    async def test_retry_skips_bad_request_and_handles_floodwait(self) -> None:
        bad_req = TelegramBadRequest(method=SendVideo(chat_id=1, video="x"), message="file is too big")
        op_bad = AsyncMock(side_effect=bad_req)
        with self.assertRaises(TelegramBadRequest):
            await run_with_retry(op_bad)
        self.assertEqual(op_bad.await_count, 1)

        flood_err = TelegramRetryAfter(
            method=SendPhoto(chat_id=1, photo="x"),
            message="Too Many Requests",
            retry_after=0,
        )
        op_flood = AsyncMock(side_effect=[flood_err, "ok"])
        with patch("services.retry.asyncio.sleep", AsyncMock()):
            res = await run_with_retry(op_flood)
        self.assertEqual(res, "ok")
        self.assertEqual(op_flood.await_count, 2)

        net_err = TelegramNetworkError(method=SendPhoto(chat_id=1, photo="x"), message="timeout")
        op_net = AsyncMock(side_effect=[net_err, "ok"])
        with (
            patch("services.retry.MAX_RETRIES", 3),
            patch("services.retry.asyncio.sleep", AsyncMock()),
        ):
            res2 = await run_with_retry(op_net)
        self.assertEqual(res2, "ok")
        self.assertEqual(op_net.await_count, 2)


class WatermarkAndAutoTagTests(unittest.IsolatedAsyncioTestCase):
    def test_normalize_and_build_auto_tags_deduplicates(self) -> None:
        self.assertEqual(normalize_custom_tags("backup, #HD  archive"), ["#backup", "#HD", "#archive"])

        tags = build_auto_tags(
            media_types=["document"],
            file_names=["notes.pdf"],
            custom_tags_raw="Study #PDF",
            existing_caption="Here is the #document for exam",
        )
        self.assertEqual(tags, ["#PDF", "#Study"])

    def test_render_watermark_placeholders(self) -> None:
        text = render_watermark(
            "{source} | {type} | {filename}",
            source_title="Tech Group",
            media_type="video_note",
            file_name="clip.mp4",
        )
        self.assertEqual(text, "Tech Group | Video Note | clip.mp4")

    def test_apply_caption_extras_truncates_utf16_safely(self) -> None:
        long_base = "🔥" * 600  # 1200 UTF-16 code units
        entities = [MessageEntity(type="bold", offset=0, length=20)]
        final_caption, final_entities = apply_caption_extras(
            long_base,
            entities,
            watermark="@MyChannel",
            tags=["#Video"],
        )
        assert final_caption is not None
        utf16_total = len(final_caption.encode("utf-16-le")) // 2
        self.assertLessEqual(utf16_total, 1024)
        self.assertTrue(final_caption.endswith("\n\n@MyChannel\n#Video"))
        self.assertIsNotNone(final_entities)

    async def test_format_album_items_only_modifies_first_captioned_item(self) -> None:
        items = [
            {"chat_id": -1001, "source_title": "Src", "media_type": "photo", "file_name": None, "caption": None},
            {"chat_id": -1001, "source_title": "Src", "media_type": "video", "file_name": "a.mp4", "caption": "Main"},
        ]
        cfg = {
            "watermark_enabled": True,
            "watermark_text": "@WM",
            "autotag_enabled": True,
            "autotag_custom_tags": "",
        }
        with patch("services.caption_formatter.get_caption_config", AsyncMock(return_value=cfg)):
            formatted = await format_album_items(items)

        self.assertIsNone(formatted[0]["caption"])
        self.assertEqual(
            formatted[1]["caption"],
            "Main\n\n@WM\n#Album #Photo #Video #MP4",
        )

    async def test_video_note_skips_caption(self) -> None:
        cfg = {
            "watermark_enabled": True,
            "watermark_text": "@WM",
            "autotag_enabled": True,
            "autotag_custom_tags": "#Extra",
        }
        with patch("services.caption_formatter.get_caption_config", AsyncMock(return_value=cfg)):
            cap, ents = await format_single_caption(
                {"media_type": "video_note", "chat_id": 1, "caption": None}
            )
        self.assertIsNone(cap)
        self.assertIsNone(ents)

    async def test_watermark_and_autotag_commands(self) -> None:
        msg = MagicMock()
        msg.from_user = MagicMock(id=999999)
        msg.answer = AsyncMock()

        set_setting = AsyncMock()
        set_bool = AsyncMock()

        with (
            patch("bot.commands.OWNER_ID", 999999),
            patch("bot.commands.database.set_setting", set_setting),
            patch("bot.commands.database.set_bool_setting", set_bool),
        ):
            await watermark_command(msg, CommandObject(prefix="/", command="watermark", args="@MyChan"))
            set_setting.assert_awaited_with("watermark_text", "@MyChan")
            set_bool.assert_awaited_with("watermark_enabled", True)

            await autotag_command(msg, CommandObject(prefix="/", command="autotag", args="HD #Archive"))
            set_setting.assert_awaited_with("autotag_custom_tags", "#HD #Archive")
            set_bool.assert_awaited_with("autotag_enabled", True)


if __name__ == "__main__":
    unittest.main()
