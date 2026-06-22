"""Fund store for database operations."""

import json
from datetime import datetime

from ..database import Database
from ..models import Fund, FundType, InvestType
from ..models.base import Market
from .base import BaseStore

_INSERT_SQL = """
    INSERT INTO funds (
        fund_code, fund_name, fund_type, market,
        invest_type, management_fee, custody_fee,
        fund_company, extra
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
    ON CONFLICT (fund_code) DO UPDATE SET
        fund_name = EXCLUDED.fund_name,
        fund_type = EXCLUDED.fund_type,
        market = EXCLUDED.market,
        invest_type = EXCLUDED.invest_type,
        management_fee = EXCLUDED.management_fee,
        custody_fee = EXCLUDED.custody_fee,
        fund_company = EXCLUDED.fund_company,
        extra = EXCLUDED.extra
"""

_SELECT_SQL = """
    SELECT fund_code, fund_name, fund_type, market,
           invest_type, management_fee, custody_fee,
           fund_company, extra
    FROM funds
"""


def _build_extra(fund: Fund) -> dict:
    """Build extra dict with fields moved from dedicated columns."""
    extra = dict(fund.extra) if fund.extra else {}
    if fund.name_short:
        extra["name_short"] = fund.name_short
    if fund.tracking_index:
        extra["tracking_index"] = fund.tracking_index
    if fund.inception_date:
        extra["inception_date"] = str(fund.inception_date)
    if fund.listing_date:
        extra["listing_date"] = str(fund.listing_date)
    return extra


class FundStore(BaseStore[Fund]):
    def _row_to_model(self, row) -> Fund:
        d = dict(row)
        extra_raw = d.get("extra")
        if isinstance(extra_raw, str):
            extra = json.loads(extra_raw) if extra_raw else {}
        else:
            extra = extra_raw or {}

        invest_type_raw = d.get("invest_type")
        invest_type = InvestType(invest_type_raw) if invest_type_raw else None

        return Fund(
            code=d["fund_code"],
            name=d["fund_name"],
            fund_type=FundType(d["fund_type"]),
            market=Market(d["market"]),
            invest_type=invest_type,
            management_fee=float(d["management_fee"]) if d.get("management_fee") else None,
            custody_fee=float(d["custody_fee"]) if d.get("custody_fee") else None,
            fund_company=d.get("fund_company"),
            extra=extra,
        )

    async def save(self, fund: Fund) -> bool:
        return await self._safe_execute(
            _INSERT_SQL,
            fund.code,
            fund.name,
            fund.fund_type.value,
            fund.market.value,
            fund.invest_type.value if fund.invest_type else None,
            fund.management_fee,
            fund.custody_fee,
            fund.fund_company,
            json.dumps(_build_extra(fund)),
            error_msg=f"Failed to save fund {fund.code}",
        )

    async def save_batch(self, funds: list[Fund]) -> int:
        if not funds:
            return 0
        args_list = [
            (
                fund.code,
                fund.name,
                fund.fund_type.value,
                fund.market.value,
                fund.invest_type.value if fund.invest_type else None,
                fund.management_fee,
                fund.custody_fee,
                fund.fund_company,
                json.dumps(_build_extra(fund)),
            )
            for fund in funds
        ]
        return await self._safe_execute_many(
            _INSERT_SQL,
            args_list,
            error_msg="Failed to save fund batch",
        )

    async def get_by_code(self, code: str) -> Fund | None:
        return await self._fetch_one(f"{_SELECT_SQL} WHERE fund_code = $1", code)

    async def get_last_update_time(self) -> datetime | None:
        """返回 funds 表最大的 updated_at，用于判断是否需要刷新。"""
        row = await Database.fetch_one("SELECT MAX(updated_at) as last_update FROM funds")
        if not row:
            return None
        return row.get("last_update")

    async def search(self, query: str, fund_type: FundType | None = None, limit: int = 20) -> list[Fund]:
        if not Database.is_enabled():
            return []

        try:
            await Database.execute("SELECT set_limit(0.2)")

            sql = f"""
                {_SELECT_SQL}
                WHERE fund_code % $1
                   OR fund_name % $1
                   OR COALESCE(extra->>'name_short', fund_name) % $1
            """
            params: list[str | int] = [query]

            if fund_type:
                sql += " AND fund_type = $2"
                params.append(fund_type.value)

            sql += (
                """ ORDER BY GREATEST(
                similarity(fund_code, $1),
                similarity(fund_name, $1),
                similarity(COALESCE(extra->>'name_short', fund_name), $1)
            ) DESC LIMIT $2"""
                if not fund_type
                else """ ORDER BY GREATEST(
                similarity(fund_code, $1),
                similarity(fund_name, $1),
                similarity(COALESCE(extra->>'name_short', fund_name), $1)
            ) DESC LIMIT $3"""
            )
            params.append(limit)

            rows = await Database.fetch_all(sql, *params)
            return [self._row_to_model(row) for row in rows]
        except Exception as e:
            self._logger.error(f"Failed to search funds: {e}")
            return []
