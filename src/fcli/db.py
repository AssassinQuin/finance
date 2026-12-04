"""SQLite 存储（aiosqlite）— fcli 唯一持久层。

模块级 API：init 幂等（建目录/建库/WAL/DDL），无 is_enabled 概念——
本地文件恒可用，缺库自动建。日期一律 ISO TEXT，读取方负责转 date。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS etf_premium_history (
    etf_code     TEXT NOT NULL,
    trade_date   TEXT NOT NULL,
    close_price  REAL NOT NULL,
    nav          REAL NOT NULL,
    premium_rate REAL NOT NULL,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (etf_code, trade_date)
);
CREATE TABLE IF NOT EXISTS asset_price_history (
    code       TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    price      REAL NOT NULL,
    data_kind  TEXT NOT NULL,
    source     TEXT NOT NULL,
    PRIMARY KEY (code, trade_date)
);
CREATE TABLE IF NOT EXISTS treasury_yield_history (
    trade_date TEXT NOT NULL,
    y2 REAL,
    y5 REAL,
    y10 REAL,
    y30 REAL,
    PRIMARY KEY (trade_date)
);
CREATE TABLE IF NOT EXISTS index_valuation_history (
    index_code    TEXT NOT NULL,
    trade_date    TEXT NOT NULL,
    pe            REAL,
    pb            REAL,
    pe_percentile REAL,
    pb_percentile REAL,
    dividend_yield REAL,
    PRIMARY KEY (index_code, trade_date)
);
CREATE TABLE IF NOT EXISTS sync_state (
    key       TEXT PRIMARY KEY,
    synced_at TEXT NOT NULL,
    scope     TEXT NOT NULL DEFAULT ''
);
"""

_conn: aiosqlite.Connection | None = None


def _default_path() -> Path:
    from fcli.config import config

    if config.db_path:
        return Path(config.db_path)
    return config.data_dir / "fcli.db"


async def init(db_path: str | Path | None = None) -> None:
    global _conn
    if _conn is not None:
        return
    path = str(db_path) if db_path else _default_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    _conn = await aiosqlite.connect(path)
    _conn.row_factory = aiosqlite.Row
    if path != ":memory:":
        await _conn.execute("PRAGMA journal_mode=WAL")
    await _conn.executescript(_SCHEMA)
    await _conn.commit()


async def close() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


@asynccontextmanager
async def session(db_path: str | Path | None = None) -> AsyncGenerator[None, None]:
    """命令级会话：init → 业务 → close。

    aiosqlite 的连接线程非 daemon——不 close 会阻塞进程退出，
    CLI 的每个 async helper 必须用本上下文管理器包住 DB 访问。
    """
    await init(db_path)
    try:
        yield
    finally:
        await close()


def _c() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("db not initialized — call db.init() first")
    return _conn


async def fetch_one(sql: str, *args: Any) -> dict | None:
    async with _c().execute(sql, args) as cur:
        row = await cur.fetchone()
        return dict(row) if row else None


async def fetch_all(sql: str, *args: Any) -> list[dict]:
    async with _c().execute(sql, args) as cur:
        return [dict(r) for r in await cur.fetchall()]


async def execute(sql: str, *args: Any) -> int:
    cur = await _c().execute(sql, args)
    await _c().commit()
    return cur.rowcount


async def execute_many(sql: str, seq_args: list[tuple]) -> int:
    cur = await _c().executemany(sql, seq_args)
    await _c().commit()
    return cur.rowcount


__all__ = ["init", "close", "session", "fetch_one", "fetch_all", "execute", "execute_many"]
