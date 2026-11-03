"""Store for asset price/NAV daily history (SQLite)."""

from datetime import date

from ...utils.logger import get_logger
from .. import db
from ..models.asset_price import AssetPricePoint

logger = get_logger("fcli.stores.assetpricehistory")

_UPSERT_SQL = """
    INSERT INTO asset_price_history (code, trade_date, price, data_kind, source)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT (code, trade_date) DO UPDATE SET
        price     = excluded.price,
        data_kind = excluded.data_kind,
        source    = excluded.source
"""


class AssetPriceHistoryStore:
    """asset_price_history 单表 upsert + 查询（SQLite；db.init 自动建表）."""

    @staticmethod
    def _row_to_model(row: dict) -> AssetPricePoint:
        return AssetPricePoint(
            code=row["code"],
            trade_date=date.fromisoformat(str(row["trade_date"])),
            price=float(row["price"]),
            data_kind=row["data_kind"],
            source=row.get("source") or "",
        )

    async def upsert_batch(self, points: list[AssetPricePoint]) -> int:
        """批量 upsert（同 code 同日覆盖）；返回写入行数。失败返回 0（R12 由调用方 warning）。"""
        if not points:
            return 0
        args_list = [(p.code, p.trade_date.isoformat(), p.price, p.data_kind, p.source) for p in points]
        try:
            return await db.execute_many(_UPSERT_SQL, args_list)
        except Exception as exc:
            logger.error(f"Failed to upsert {len(points)} price points: {exc}")
            return 0

    async def get_history(self, code: str, since: date | None = None) -> list[AssetPricePoint]:
        if since:
            rows = await db.fetch_all(
                "SELECT * FROM asset_price_history WHERE code = ? AND trade_date >= ? ORDER BY trade_date",
                code,
                since.isoformat(),
            )
        else:
            rows = await db.fetch_all(
                "SELECT * FROM asset_price_history WHERE code = ? ORDER BY trade_date",
                code,
            )
        return [self._row_to_model(r) for r in rows]

    async def get_summary(self, codes: list[str]) -> list[dict]:
        """每只资产的行数与日期范围（命令输出用）。"""
        if not codes:
            return []
        placeholders = ", ".join("?" for _ in codes)
        return await db.fetch_all(
            f"""
            SELECT code, COUNT(*) AS n, MIN(trade_date) AS first_date, MAX(trade_date) AS last_date
            FROM asset_price_history
            WHERE code IN ({placeholders})
            GROUP BY code
            """,
            *codes,
        )
