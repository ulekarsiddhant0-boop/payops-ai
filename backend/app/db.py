"""Transactional database access for the simulator and operations API."""
from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from threading import Lock, RLock
from typing import Any
from uuid import uuid4

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout, TooManyRequests


class DatabaseUnavailable(RuntimeError):
    """The application could not borrow a working PostgreSQL connection."""


class Connection:
    def __init__(self, raw: Any, postgres: bool):
        self.raw = raw
        self.postgres = postgres

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        return self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, params)

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> Any:
        cursor = self.raw.cursor()
        cursor.executemany(sql.replace("?", "%s") if self.postgres else sql, rows)
        return cursor


class Database:
    def __init__(self, path_or_dsn: str | Path):
        value = str(path_or_dsn)
        self.postgres = value.startswith(("postgresql://", "postgres://"))
        self.location = value.removeprefix("sqlite:///")
        self.shared_memory = self.location == ":memory:"
        self._keeper = None
        self._pool: ConnectionPool | None = None
        self._pool_lock = Lock()
        self._memory_lock = RLock()
        if self.shared_memory:
            self.location = f"file:payops-{uuid4().hex}?mode=memory&cache=shared"

    def _open_sqlite(self, *, keeper: bool = False) -> sqlite3.Connection:
        raw = sqlite3.connect(self.location, timeout=15, uri=self.shared_memory, check_same_thread=not keeper)
        raw.row_factory = sqlite3.Row
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("PRAGMA busy_timeout = 15000")
        if not self.shared_memory:
            # WAL-safe durability with dramatically lower fsync overhead on local SQLite.
            raw.execute("PRAGMA synchronous = NORMAL")
            raw.execute("PRAGMA temp_store = MEMORY")
            raw.execute("PRAGMA cache_size = -65536")
        return raw

    def _postgres_pool(self) -> ConnectionPool:
        with self._pool_lock:
            if self._pool is None:
                self._pool = ConnectionPool(
                    self.location, kwargs={"row_factory": dict_row, "connect_timeout": 5},
                    open=False, min_size=2, max_size=6, timeout=8, max_waiting=24,
                )
                self._pool.open()
            return self._pool

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self.postgres:
            try:
                with self._postgres_pool().connection() as raw:
                    yield raw
            except (PoolTimeout, TooManyRequests) as exc:
                raise DatabaseUnavailable("The database is temporarily unavailable.") from exc
        elif self.shared_memory:
            # Shared-cache SQLite cannot wait for a table lock via busy_timeout.
            with self._memory_lock, self._sqlite_connection() as raw:
                yield raw
        else:
            with self._sqlite_connection() as raw:
                yield raw

    @contextmanager
    def _sqlite_connection(self) -> Iterator[sqlite3.Connection]:
        raw = self._open_sqlite()
        try:
            yield raw
        finally:
            raw.close()

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        with self._connection() as raw:
            if self.postgres:
                raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            else:
                raw.execute("BEGIN")
            yield Connection(raw, self.postgres)

    @contextmanager
    def transaction(self, write: bool = True) -> Iterator[Connection]:
        if not write:
            with self.connect() as conn:
                yield conn
            return
        with self._connection() as raw:
            try:
                if self.postgres:
                    # Serialize short operations that may update several independent records.
                    raw.execute("SELECT pg_advisory_xact_lock(1596334630)")
                else:
                    raw.execute("BEGIN IMMEDIATE")
                yield Connection(raw, self.postgres)
                raw.commit()
            except BaseException:
                raw.rollback()
                raise

    def initialize(self) -> None:
        if self.postgres:
            self._postgres_pool().wait(timeout=20)
        if self.shared_memory and self._keeper is None:
            self._keeper = self._open_sqlite(keeper=True)
        if not self.postgres and not self.shared_memory:
            Path(self.location).resolve().parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as raw:
                raw.execute("PRAGMA journal_mode = WAL")
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        with self.transaction() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
            applied = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
            for path in sorted(migrations.glob("*.sql")):
                if path.name in applied:
                    continue
                for statement in path.read_text(encoding="utf-8-sig").split(";"):
                    if statement.strip():
                        conn.execute(statement)
                conn.execute("INSERT INTO schema_migrations (name) VALUES (?)", (path.name,))

    def check(self) -> None:
        with self.connect() as conn:
            conn.execute("SELECT 1").fetchone()

    def clone_in_memory(self) -> Database:
        copy = Database(":memory:")
        copy._keeper = copy._open_sqlite(keeper=True)
        try:
            with self._connection() as source:
                source.backup(copy._keeper)
        except BaseException:
            copy.close()
            raise
        return copy

    def close(self) -> None:
        with self._pool_lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None
        with self._memory_lock:
            if self._keeper is not None:
                self._keeper.close()
                self._keeper = None


def configured_database() -> Database:
    return Database(os.environ.get("PAYOPS_DATABASE_URL", "data/payops.db"))
