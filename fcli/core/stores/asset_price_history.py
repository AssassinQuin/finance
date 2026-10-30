"""Store for asset price/NAV daily history."""

from datetime import date

from ..database import Database
from ..models.asset_price import AssetPricePoint
from .base import BaseStore

_UPSERT_SQL = """
    INSERT INTO asset_price_history (code, trade_date, price, data_kind, source)
    VALUES ($1, $2, $3, $4, $5)
    ON CONFLICT (code, trade_date) DO UPDATE SET
        price     = EXCLUDED.price,
        data_kind = EXCLUDED.data_kind,
        source    = EXCLUDED.source
"""


class AssetPriceHistoryStore(BaseStore[AssetPricePoint]):
    """asset_price_history 单表 upsert + 查询."""

    def _row_to_model(self, row) -> AssetPricePoint:
        d = dict(row)
        return AssetPricePoint(
            code=d["code"],
            trade_date=d.get("trade_date"),
            price=float(d["price"]),
            data_kind=d["data_kind"],
            source=d.get("source") or "",
        )

    async def ensure_schema(self) -> None:
        if not Database.is_enabled():
            return
        await Database.execute(
            """
            CREATE TABLE IF NOT EXISTS asset_price_history (
                code        TEXT NOT NULL,
                trade_date  DATE NOT NULL,
                price       NUMERIC(15, 6) NOT NULL CHECK (price > 0),
                data_kind   TEXT NOT NULL,
                source      TEXT,
                PRIMARY KEY (code, trade_date)
            )
            """
        )
        await Database.execute(
            "CREATE INDEX IF NOT EXISTS idx_asset_price_history_date ON asset_price_history (trade_date)"
        )

    async def upsert_batch(self, points: list[AssetPricePoint]) -> int:
        """批量 upsert（同 code 同日覆盖）；返回写入行数。"""
        if not points:
            return 0
        args_list = [(p.code, p.trade_date, p.price, p.data_kind, p.source) for p in points]
        return await self._safe_execute_many(
            _UPSERT_SQL,
            args_list,
            error_msg=f"Failed to upsert {len(points)} price points",
        )

    async def get_history(self, code: str, since: date | None = None) -> list[AssetPricePoint]:
        if since:
            return await self._fetch_all(
                "SELECT * FROM asset_price_history WHERE code = $1 AND trade_date >= $2 ORDER BY trade_date",
                code,
                since,
            )
        return await self._fetch_all(
            "SELECT * FROM asset_price_history WHERE code = $1 ORDER BY trade_date",
            code,
        )

    async def get_summary(self, codes: list[str]) -> list[dict]:
        """每只资产的行数与日期范围（命令输出用）。"""
        if not codes:
            return []
        placeholders = ", ".join(f"${i + 1}" for i in range(len(codes)))
        return await self._fetch_raw_all(
            f"""
            SELECT code, COUNT(*) AS n, MIN(trade_date) AS first_date, MAX(trade_date) AS last_date
            FROM asset_price_history
            WHERE code IN ({placeholders})
            GROUP BY code
            """,
            *codes,
        )
