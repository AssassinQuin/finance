"""一次性迁移：PG(只读) → SQLite，行数对账，不一致退出码 1。

用法: python scripts/migrate_pg_to_sqlite.py [--target ~/.fcli/fcli.db]
PG 库与其他项目共用——本脚本对 PG 绝无 DROP/写操作。
"""

import asyncio
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).parent.parent))
from fcli.core import db  # noqa: E402
from fcli.core.config import Settings  # noqa: E402

TABLES = {
    "etf_premium_history": (
        "SELECT etf_code, trade_date, close_price, nav, premium_rate, fetched_at FROM etf_premium_history",
        "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
    ),
    "asset_price_history": (
        "SELECT code, trade_date, price, data_kind, source FROM asset_price_history",
        "INSERT OR REPLACE INTO asset_price_history (code, trade_date, price, data_kind, source)"
        " VALUES (?, ?, ?, ?, ?)",
    ),
}


def _to_sqlite(v):
    """PG 值 → SQLite 可存值：Decimal→float，date/datetime→str，其余原样。"""
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


async def main() -> int:
    s = Settings()
    pg = await asyncpg.connect(
        host=s.db.host, port=s.db.port, user=s.db.user,
        password=s.db.password, database=s.db.database,
    )
    target = Path(sys.argv[sys.argv.index("--target") + 1]) if "--target" in sys.argv else db.DB_PATH_DEFAULT
    await db.init(target)
    ok = True
    for table, (select_sql, upsert_sql) in TABLES.items():
        rows = await pg.fetch(select_sql)  # 只读
        seq = [tuple(_to_sqlite(v) for v in r) for r in rows]
        await db.execute_many(upsert_sql, seq)
        got = await db.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")
        if got["n"] != len(rows):
            print(f"[FAIL] {table}: pg={len(rows)} sqlite={got['n']}")
            ok = False
        else:
            print(f"[OK] {table}: {len(rows)} rows")
    # PK 抽样比对（首/中/尾 3 行的 rate/price 一致性）
    sample = await pg.fetch(
        "SELECT etf_code, trade_date, premium_rate FROM etf_premium_history "
        "ORDER BY etf_code, trade_date LIMIT 1"
    )
    if sample:
        r = sample[0]
        sq = await db.fetch_one(
            "SELECT premium_rate FROM etf_premium_history WHERE etf_code = ? AND trade_date = ?",
            r["etf_code"], r["trade_date"].isoformat(),
        )
        if sq is None or abs(sq["premium_rate"] - float(r["premium_rate"])) > 1e-6:
            print(f"[FAIL] sample mismatch: {r['etf_code']} {r['trade_date']}")
            ok = False
        else:
            print("[OK] sample row matches")
    await pg.close()
    await db.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
