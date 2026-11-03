"""Store for ETF premium/discount history (SQLite)."""

from datetime import date

from ...utils.logger import get_logger
from .. import db
from ..models.etf_premium import ETFPremiumHistory

logger = get_logger("fcli.stores.etfpremium")


class ETFPremiumStore:
    """etf_premium_history 表：按 (etf_code, trade_date) upsert。

    SQLite 恒可用（db.init 自动建库建表），故无 ensure_schema/is_enabled。
    trade_date 以 ISO TEXT 落库，读取时 fromisoformat 还原 date。
    """

    @staticmethod
    def _row_to_model(row: dict) -> ETFPremiumHistory:
        return ETFPremiumHistory(
            etf_code=row["etf_code"],
            etf_name="",
            trade_date=date.fromisoformat(str(row["trade_date"])),
            close_price=float(row["close_price"]),
            nav=float(row["nav"]),
            premium_rate=float(row["premium_rate"]),
        )

    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        """Upsert daily records by (etf_code, trade_date)."""
        if not records:
            return False
        try:
            count = await db.execute_many(
                """
                INSERT INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (etf_code, trade_date) DO UPDATE SET
                    close_price = excluded.close_price,
                    nav = excluded.nav,
                    premium_rate = excluded.premium_rate,
                    fetched_at = datetime('now')
                """,
                [(r.etf_code, r.trade_date.isoformat(), r.close_price, r.nav, r.premium_rate) for r in records],
            )
        except Exception as exc:  # R12：失败显性化由调用方 warning/标记，不静默
            logger.error(f"Failed to save ETF premium history: {exc}")
            return False
        return count == len(records)

    async def get_history(self, codes: list[str], limit: int = 500) -> list[ETFPremiumHistory]:
        """Read recent history for selected codes (trade_date DESC)."""
        if not codes:
            return []
        placeholders = ", ".join("?" for _ in codes)
        rows = await db.fetch_all(
            f"""
            SELECT etf_code, trade_date, close_price, nav, premium_rate, fetched_at
            FROM etf_premium_history
            WHERE etf_code IN ({placeholders})
            ORDER BY trade_date DESC, etf_code
            LIMIT ?
            """,
            *codes,
            limit,
        )
        return [self._row_to_model(r) for r in rows]

    async def get_latest(self, codes: list[str]) -> list[ETFPremiumHistory]:
        """Read the latest record for each selected code."""
        records = await self.get_history(codes, limit=len(codes) * 500)
        latest: dict[str, ETFPremiumHistory] = {}
        for record in records:
            if record.etf_code not in latest:
                latest[record.etf_code] = record
        return [latest[code] for code in codes if code in latest]

    async def get_last_update(self, code: str) -> str | None:
        row = await db.fetch_one(
            "SELECT MAX(fetched_at) AS last_update FROM etf_premium_history WHERE etf_code = ?",
            code,
        )
        return row.get("last_update") if row else None
