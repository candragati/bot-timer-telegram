"""Async SQLite access layer built on :mod:`aiosqlite`.

The schema mirrors the tables the legacy code queried with raw SQL. Every
statement is ``CREATE TABLE IF NOT EXISTS`` so an existing production
``database`` file keeps working untouched; columns added after the original
schema (``daftar_timer.repeat_seconds``) are applied through additive
``ALTER TABLE`` migrations guarded by ``PRAGMA table_info``.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Iterable, Sequence

import aiosqlite

#: DDL statements for every table referenced by the bot. Column sets are
#: derived from the SQL in the original ``timerbot31.py`` / ``modul`` tree.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS daftar_timer (
        waktu TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        pesan TEXT,
        done INTEGER DEFAULT 0,
        sholat TEXT,
        kota TEXT,
        repeat_seconds INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS afk (
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        teks TEXT,
        hapus INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bio (
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        teks TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS me (
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        teks TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS reputasi (
        tanggal TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        reputasi_good INTEGER DEFAULT 0,
        reputasi_bad INTEGER DEFAULT 0,
        alasan TEXT,
        user_id_from INTEGER,
        user_name_from TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS setting (
        chat_id INTEGER,
        chat_type TEXT,
        fitur TEXT,
        variabel TEXT,
        UNIQUE(chat_id, fitur)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bot_config (
        key TEXT PRIMARY KEY,
        value TEXT,
        updated_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blacklist (
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        mute INTEGER DEFAULT 0,
        tanggal TEXT,
        mute_sampe_tanggal TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS new_members (
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        age INTEGER DEFAULT 0,
        done INTEGER DEFAULT 0,
        waktu TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS media (
        nomor INTEGER,
        waktu TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        media_tipe TEXT,
        media_keyword TEXT,
        media_id TEXT,
        thumb_id TEXT,
        image_size TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qotd (
        nomor INTEGER,
        waktu TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        user_id INTEGER,
        user_name TEXT,
        quote TEXT,
        hapus INTEGER DEFAULT 0,
        hit INTEGER DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rekam (
        nomor INTEGER,
        waktu TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        chat_title TEXT,
        judul TEXT,
        baca INTEGER,
        tulis INTEGER,
        done INTEGER DEFAULT 0,
        author TEXT,
        author_id INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rekam_log (
        nomor INTEGER,
        waktu TEXT,
        chat_id INTEGER,
        user_id INTEGER,
        username TEXT,
        nama TEXT,
        message_chat TEXT,
        message_media TEXT,
        message_id INTEGER,
        reply_to INTEGER,
        edited INTEGER DEFAULT 0,
        image_size TEXT,
        forward_username TEXT,
        forward_name TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kawalCorona (
        tanggal TEXT,
        chat_id INTEGER,
        area TEXT,
        positif INTEGER,
        sembuh INTEGER,
        meninggal INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS kawalCoronaSub (
        waktu TEXT,
        chat_id INTEGER,
        chat_type TEXT,
        area TEXT,
        positif INTEGER,
        sembuh INTEGER,
        meninggal INTEGER,
        langganan INTEGER DEFAULT 0,
        waktu_berikutnya TEXT,
        done INTEGER DEFAULT 0
    )
    """,
)


#: Index statements created alongside the schema (idempotent). ``daftar_timer``
#: is polled every second for ``done = 0 AND waktu <= ?`` and queried per user by
#: ``/agenda``: without these the poll degrades to a full table scan as completed
#: rows accumulate.
INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_daftar_timer_due ON daftar_timer(done, waktu)",
    "CREATE INDEX IF NOT EXISTS idx_daftar_timer_user "
    "ON daftar_timer(chat_id, user_id, done)",
)


#: Additive column migrations for databases created before the column existed.
#: Each entry is ``(table, column, column_definition)``.
COLUMN_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("daftar_timer", "repeat_seconds", "INTEGER DEFAULT 0"),
    ("reputasi", "username", "TEXT"),
)

#: Wide columns of the old ``setting`` table, migrated to EAV rows
#: ``(chat_id, chat_type, fitur, variabel)`` when an existing DB is opened.
LEGACY_SETTING_COLUMNS: tuple[str, ...] = (
    "english_day", "asl", "spam", "nsfw", "sosmed", "youtube", "reddit",
    "ig", "fb", "tiktok", "twitter", "threads",
)


class Database:
    """Thin async wrapper around a single ``aiosqlite`` connection.

    Calls are serialised with a lock so concurrent handlers cannot interleave
    an ``execute`` with another coroutine's ``commit``.
    """

    def __init__(self, path: str | Path) -> None:
        self._path = str(path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    @property
    def path(self) -> str:
        return self._path

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() must be awaited before use")
        return self._conn

    async def connect(self) -> None:
        async with self._lock:
            if self._conn is not None:
                return
            if self._path != ":memory:":
                Path(self._path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = await aiosqlite.connect(self._path)
            if self._path != ":memory:":
                # WAL lets readers proceed while a write is in progress and makes
                # the file resilient to a crash mid-commit.
                await (await self._conn.execute("PRAGMA journal_mode = WAL")).close()
            await self._conn.execute("PRAGMA synchronous = NORMAL")
            await self._conn.execute("PRAGMA foreign_keys = ON")
            await self._conn.execute("PRAGMA busy_timeout = 5000")
            # Schema is created under the same lock so a concurrent connect()
            # can never observe a half-initialised connection.
            await self._init_schema_locked()
            await self._apply_migrations_locked()

    async def close(self) -> None:
        async with self._lock:
            if self._conn is not None:
                await self._conn.close()
                self._conn = None

    async def _init_schema_locked(self) -> None:
        conn = self._require_conn()
        await conn.executescript(";\n".join(SCHEMA_STATEMENTS + INDEX_STATEMENTS))
        await conn.commit()

    async def _migrate_setting_table_locked(self, conn) -> None:
        """Rebuild the legacy wide ``setting`` table as EAV rows (idempotent)."""
        cursor = await conn.execute("PRAGMA table_info(setting)")
        columns = [row[1] for row in await cursor.fetchall()]
        await cursor.close()
        if not columns or "fitur" in columns:
            return
        legacy = [name for name in LEGACY_SETTING_COLUMNS if name in columns]
        await conn.execute("ALTER TABLE setting RENAME TO setting_legacy")
        await conn.execute(
            "CREATE TABLE setting (chat_id INTEGER, chat_type TEXT, fitur TEXT, "
            "variabel TEXT, UNIQUE(chat_id, fitur))"
        )
        for field in legacy:
            await conn.execute(
                f"INSERT OR IGNORE INTO setting (chat_id, chat_type, fitur, variabel) "
                f"SELECT chat_id, chat_type, '{field}', {field} FROM setting_legacy "
                f"WHERE {field} IS NOT NULL"
            )
        await conn.execute("DROP TABLE setting_legacy")

    async def _apply_migrations_locked(self) -> None:
        conn = self._require_conn()
        await self._migrate_setting_table_locked(conn)
        for table, column, definition in COLUMN_MIGRATIONS:
            cursor = await conn.execute(f"PRAGMA table_info({table})")
            columns = {row[1] for row in await cursor.fetchall()}
            await cursor.close()
            if column not in columns:
                await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        await conn.commit()

    async def init_schema(self) -> None:
        async with self._lock:
            await self._init_schema_locked()
            await self._apply_migrations_locked()

    async def apply_migrations(self) -> None:
        """Add columns introduced after the legacy schema (idempotent)."""
        async with self._lock:
            await self._apply_migrations_locked()

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run a write statement and return the number of affected rows."""
        conn = self._require_conn()
        async with self._lock:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            rowcount = cursor.rowcount
            await cursor.close()
            return rowcount

    async def insert(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run an INSERT and return the new rowid atomically.

        ``execute`` + a separate ``SELECT last_insert_rowid()`` is a race: another
        coroutine can insert between the two awaits and return its rowid. Both
        statements run here under one lock hold.
        """
        conn = self._require_conn()
        async with self._lock:
            cursor = await conn.execute(sql, params)
            await conn.commit()
            rowid = cursor.lastrowid
            await cursor.close()
            return int(rowid or 0)

    async def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> None:
        conn = self._require_conn()
        async with self._lock:
            await conn.executemany(sql, list(seq_of_params))
            await conn.commit()

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        conn = self._require_conn()
        async with self._lock:
            cursor = await conn.execute(sql, params)
            rows = await cursor.fetchall()
            await cursor.close()
            return [tuple(row) for row in rows]

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = await self.fetch_one(sql, params)
        return row[0] if row else None

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["Transaction"]:
        """Hold the connection lock across several statements (commit/rollback).

        Use for read-modify-write sequences (check-then-insert, claim-then-send)
        that must not interleave with another coroutine::

            async with db.transaction() as tx:
                count = await tx.scalar("SELECT COUNT(*) ...")
                if count < limit:
                    await tx.execute("INSERT ...")
        """
        conn = self._require_conn()
        async with self._lock:
            tx = Transaction(conn)
            try:
                yield tx
                await conn.commit()
            except BaseException:
                await conn.rollback()
                raise


class Transaction:
    """Statements executed inside :meth:`Database.transaction` (lock held)."""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        cursor = await self._conn.execute(sql, params)
        rowcount = cursor.rowcount
        await cursor.close()
        return rowcount

    async def insert(self, sql: str, params: Sequence[Any] = ()) -> int:
        cursor = await self._conn.execute(sql, params)
        rowid = cursor.lastrowid
        await cursor.close()
        return int(rowid or 0)

    async def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        cursor = await self._conn.execute(sql, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [tuple(row) for row in rows]

    async def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
        rows = await self.fetch_all(sql, params)
        return rows[0] if rows else None

    async def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = await self.fetch_one(sql, params)
        return row[0] if row else None
