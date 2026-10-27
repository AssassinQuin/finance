"""Store for ETF premium/discount history."""

from datetime import datetime

from ..database import Database
from ..models.etf_premium import ETFPremiumHistory
from .base import BaseStore


class ETFPremiumStore(BaseStore[ETFPremiumHistory]):
    """Flat table store for ETF daily premium/discount records."""

    def _row_to_model(self, row) -> ETFPremiumHistory:
        data = dict(row)
        return ETFPremiumHistory(
            etf_code=data["etf_code"],
            etf_name=data["etf_name"],
            trade_date=data["trade_date"],
            close_price=float(data["close_price"]),
            nav=float(data["nav"]),
            premium_rate=float(data["premium_rate"]),
            fetched_at=data.get("fetched_at"),
        )

    async def ensure_schema(self) -> None:
        if not Database.is_enabled():
            return

        await Database.execute(
            """
            CREATE TABLE IF NOT EXISTS etf_premium_history (
                etf_code VARCHAR(20) NOT NULL,
                etf_name VARCHAR(100) NOT NULL,
                trade_date DATE NOT NULL,
                close_price NUMERIC(15, 6) NOT NULL CHECK (close_price > 0),
                nav NUMERIC(15, 6) NOT NULL CHECK (nav > 0),
                premium_rate NUMERIC(10, 6) NOT NULL,
                fetched_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (etf_code, trade_date)
            )
            """
        )
        await Database.execute(
            "CREATE INDEX IF NOT EXISTS idx_etf_premium_history_trade_date ON etf_premium_history (trade_date)"
        )

    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        """Upsert daily records by (etf_code, trade_date)."""
        if not records:
            return False

        count = await self._safe_execute_many(
            """
            INSERT INTO etf_premium_history
                (etf_code, etf_name, trade_date, close_price, nav, premium_rate)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (etf_code, trade_date) DO UPDATE SET
                etf_name = EXCLUDED.etf_name,
                close_price = EXCLUDED.close_price,
                nav = EXCLUDED.nav,
                premium_rate = EXCLUDED.premium_rate,
                fetched_at = CURRENT_TIMESTAMP
            """,
            [
                (
                    record.etf_code,
                    record.etf_name,
                    record.trade_date,
                    record.close_price,
                    record.nav,
                    record.premium_rate,
                )
                for record in records
            ],
            error_msg="Failed to save ETF premium history",
        )
        return count == len(records)

    async def get_history(self, codes: list[str], limit: int = 500) -> list[ETFPremiumHistory]:
        """Read recent history for selected codes."""
        if not codes:
            return []

        placeholders = ", ".join(f"${index + 2}" for index in range(len(codes)))
        return await self._fetch_all(
            f"""
            SELECT etf_code, etf_name, trade_date, close_price, nav, premium_rate, fetched_at
            FROM etf_premium_history
            WHERE etf_code IN ({placeholders})
            ORDER BY trade_date DESC, etf_code
            LIMIT $1
            """,
            limit,
            *codes,
        )

    async def get_latest(self, codes: list[str]) -> list[ETFPremiumHistory]:
        """Read the latest record for each selected code."""
        records = await self.get_history(codes, limit=len(codes) * 500)
        latest: dict[str, ETFPremiumHistory] = {}
        for record in records:
            if record.etf_code not in latest:
                latest[record.etf_code] = record
        return [latest[code] for code in codes if code in latest]

    async def get_last_update(self, code: str) -> datetime | None:
        row = await self._fetch_raw_one(
            "SELECT MAX(fetched_at) AS last_update FROM etf_premium_history WHERE etf_code = $1",
            code,
        )
        return row.get("last_update") if row else None
