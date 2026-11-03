"""db.py — aiosqlite 模块级 API（真实文件建库 + :memory: 往返验证）。"""

from pathlib import Path

import pytest

from fcli.core import db


async def test_init_creates_missing_dir_and_file(tmp_path: Path):
    target = tmp_path / "nested" / "fcli.db"
    await db.init(target)
    assert target.exists()
    await db.close()


async def test_init_idempotent(tmp_path: Path):
    p = tmp_path / "a.db"
    await db.init(p)
    await db.init(p)  # 第二次不抛
    await db.close()


async def test_init_memory_skips_wal():
    """:memory: 不支持 WAL pragma——init 必须跳过而非报错。"""
    await db.init(":memory:")
    await db.close()


async def test_upsert_and_fetch_roundtrip(tmp_path: Path):
    await db.init(tmp_path / "b.db")
    await db.execute(
        "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate)"
        " VALUES (?, ?, ?, ?, ?)",
        "513100",
        "2026-10-30",
        2.239,
        1.8983,
        17.95,
    )
    row = await db.fetch_one("SELECT * FROM etf_premium_history WHERE etf_code = ?", "513100")
    assert row is not None
    assert row["trade_date"] == "2026-10-30"
    assert row["premium_rate"] == pytest.approx(17.95)
    rows = await db.fetch_all("SELECT * FROM etf_premium_history")
    assert len(rows) == 1
    await db.close()


async def test_execute_many_bulk_insert(tmp_path: Path):
    await db.init(tmp_path / "c.db")
    n = await db.execute_many(
        "INSERT OR REPLACE INTO asset_price_history (code, trade_date, price, data_kind, source)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            ("510300", "2026-10-30", 4.01, "close", "kline"),
            ("510300", "2026-10-31", 4.02, "close", "kline"),
            ("159915", "2026-10-30", 2.10, "close", "kline"),
        ],
    )
    assert n == 3
    total = await db.fetch_one("SELECT COUNT(*) AS n FROM asset_price_history")
    assert total["n"] == 3
    await db.close()


async def test_fetch_one_empty_returns_none(tmp_path: Path):
    await db.init(tmp_path / "d.db")
    assert await db.fetch_one("SELECT * FROM etf_premium_history WHERE etf_code = ?", "NOPE") is None
    await db.close()


async def test_without_init_raises():
    db._conn = None
    with pytest.raises(RuntimeError, match="not initialized"):
        await db.fetch_one("SELECT 1")


async def test_session_closes_connection(tmp_path: Path):
    """session() 退出后连接必须关闭（aiosqlite 非 daemon 线程会阻塞进程退出）。"""
    async with db.session(tmp_path / "e.db"):
        await db.execute(
            "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate)"
            " VALUES (?, ?, ?, ?, ?)",
            "X",
            "2026-01-01",
            1.0,
            1.0,
            0.0,
        )
    assert db._conn is None  # 退出即关
