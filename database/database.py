"""
SQLite database service.
"""

from __future__ import annotations

import aiosqlite

from config.settings import (
    AUTOTAG_CUSTOM_TAGS,
    AUTOTAG_ENABLED,
    DATABASE,
    WATERMARK_ENABLED,
    WATERMARK_TEXT,
)


class Database:
    """
    Database service for mirror mappings and persistent bot settings.
    """

    def __init__(self) -> None:
        self.database = DATABASE

    async def initialize(self) -> None:
        async with aiosqlite.connect(self.database) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS mirrors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_chat_id INTEGER NOT NULL,
                    destination_chat_id INTEGER NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(source_chat_id, destination_chat_id)
                );
                """
            )

            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

            defaults = [
                ("watermark_enabled", "1" if WATERMARK_ENABLED else "0"),
                ("watermark_text", WATERMARK_TEXT),
                ("autotag_enabled", "1" if AUTOTAG_ENABLED else "0"),
                ("autotag_custom_tags", AUTOTAG_CUSTOM_TAGS),
            ]
            await db.executemany(
                """
                INSERT OR IGNORE INTO bot_settings(key, value)
                VALUES (?, ?)
                """,
                defaults,
            )

            await db.commit()

    async def get_setting(self, key: str, default: str = "") -> str:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute(
                """
                SELECT value
                FROM bot_settings
                WHERE key = ?
                LIMIT 1
                """,
                (key,),
            )
            row = await cursor.fetchone()
            return row[0] if row else default

    async def set_setting(self, key: str, value: str) -> None:
        async with aiosqlite.connect(self.database) as db:
            await db.execute(
                """
                INSERT INTO bot_settings(key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (key, value),
            )
            await db.commit()

    async def get_bool_setting(self, key: str, default: bool = False) -> bool:
        raw = await self.get_setting(key, "1" if default else "0")
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    async def set_bool_setting(self, key: str, enabled: bool) -> None:
        await self.set_setting(key, "1" if enabled else "0")

    async def add_mirror(
        self,
        source_chat_id: int,
        destination_chat_id: int,
    ) -> bool:
        async with aiosqlite.connect(self.database) as db:
            try:
                await db.execute(
                    """
                    INSERT INTO mirrors(
                        source_chat_id,
                        destination_chat_id
                    )
                    VALUES (?,?)
                    """,
                    (source_chat_id, destination_chat_id),
                )
                await db.commit()
                return True
            except aiosqlite.IntegrityError:
                return False

    async def remove_mirror(
        self,
        source_chat_id: int,
        destination_chat_id: int,
    ) -> bool:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute(
                """
                DELETE FROM mirrors
                WHERE source_chat_id = ?
                AND destination_chat_id = ?
                """,
                (source_chat_id, destination_chat_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def get_destinations(self, source_chat_id: int) -> list[int]:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute(
                """
                SELECT destination_chat_id
                FROM mirrors
                WHERE source_chat_id = ?
                AND enabled = 1
                """,
                (source_chat_id,),
            )
            rows = await cursor.fetchall()
            return [row[0] for row in rows]

    async def list_mirrors(self) -> list[tuple[int, int]]:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute(
                """
                SELECT
                    source_chat_id,
                    destination_chat_id
                FROM mirrors
                ORDER BY id ASC
                """
            )
            return await cursor.fetchall()

    async def count_mirrors(self) -> int:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute("SELECT COUNT(*) FROM mirrors")
            row = await cursor.fetchone()
            return int(row[0]) if row else 0

    async def mirror_exists(
        self,
        source_chat_id: int,
        destination_chat_id: int,
    ) -> bool:
        async with aiosqlite.connect(self.database) as db:
            cursor = await db.execute(
                """
                SELECT id
                FROM mirrors
                WHERE source_chat_id = ?
                AND destination_chat_id = ?
                LIMIT 1
                """,
                (source_chat_id, destination_chat_id),
            )
            return await cursor.fetchone() is not None


database = Database()
