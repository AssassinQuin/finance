"""Fund store for database operations."""

import json

from ...utils.logger import get_logger
from ..database import Database
from ..models import Fund, FundType, InvestType
from ..models.base import Market

logger = get_logger("fcli.store.fund")

_INSERT_SQL = """
    INSERT INTO funds (
        fund_code, fund_name, fund_name_short, fund_type, market,
        invest_type, management_fee, custody_fee,
        fund_company, tracking_index, inception_date, listing_date,
        is_active, extra
    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
    ON CONFLICT (fund_code) DO UPDATE SET
        fund_name = EXCLUDED.fund_name,
        fund_name_short = EXCLUDED.fund_name_short,
        fund_type = EXCLUDED.fund_type,
        market = EXCLUDED.market,
        invest_type = EXCLUDED.invest_type,
        management_fee = EXCLUDED.management_fee,
        custody_fee = EXCLUDED.custody_fee,
        fund_company = EXCLUDED.fund_company,
        tracking_index = EXCLUDED.tracking_index,
        inception_date = EXCLUDED.inception_date,
        listing_date = EXCLUDED.listing_date,
        is_active = EXCLUDED.is_active,
        extra = EXCLUDED.extra
"""


class FundStore:
    async def save(self, fund: Fund) -> bool:
        if not Database.is_enabled():
            return False

        try:
            await Database.execute(
                _INSERT_SQL,
                fund.code,
                fund.name,
                fund.name_short,
                fund.fund_type.value,
                fund.market.value,
                fund.invest_type.value if fund.invest_type else None,
                fund.management_fee,
                fund.custody_fee,
                fund.fund_company,
                fund.tracking_index,
                fund.inception_date,
                fund.listing_date,
                fund.is_active,
                fund.extra,
            )
            return True
        except Exception as e:
            logger.error(f"Failed to save fund {fund.code}: {e}")
            return False

    async def save_batch(self, funds: list[Fund]) -> int:
        if not Database.is_enabled():
            return 0

        try:
            args_list = [
                (
                    fund.code,
                    fund.name,
                    fund.name_short,
                    fund.fund_type.value,
                    fund.market.value,
                    fund.invest_type.value if fund.invest_type else None,
                    fund.management_fee,
                    fund.custody_fee,
                    fund.fund_company,
                    fund.tracking_index,
                    fund.inception_date,
                    fund.listing_date,
                    fund.is_active,
                    fund.extra,
                )
                for fund in funds
            ]
            await Database.execute_many(_INSERT_SQL, args_list)
            return len(funds)
        except Exception as e:
            logger.error(f"Failed to save fund batch: {e}")
            return 0

    async def get_by_code(self, code: str) -> Fund | None:
        if not Database.is_enabled():
            return None

        try:
            row = await Database.fetch_one(
                """
                SELECT fund_code, fund_name, fund_name_short, fund_type, market,
                       invest_type, management_fee, custody_fee,
                       fund_company, tracking_index, inception_date, listing_date,
                       is_active, extra
                FROM funds
                WHERE fund_code = $1
                """,
                code,
            )
            if not row:
                return None
            return self._row_to_model(dict(row))
        except Exception as e:
            logger.error(f"Failed to get fund {code}: {e}")
            return None

    async def search(
        self,
        query: str,
        fund_type: FundType | None = None,
        limit: int = 20,
    ) -> list[Fund]:
        if not Database.is_enabled():
            return []

        try:
            await Database.execute("SELECT set_limit(0.2)")

            sql = """
                SELECT fund_code, fund_name, fund_name_short, fund_type, market,
                       invest_type, management_fee, custody_fee,
                       fund_company, tracking_index, inception_date, listing_date,
                       is_active, extra
                FROM funds
                WHERE fund_code % $1
                   OR fund_name % $1
                   OR COALESCE(fund_name_short, fund_name) % $1
            """
            params: list[str | int] = [query]

            if fund_type:
                sql += " AND fund_type = $2"
                params.append(fund_type.value)

            sql += (
                """ ORDER BY GREATEST(
                similarity(fund_code, $1),
                similarity(fund_name, $1),
                similarity(COALESCE(fund_name_short, fund_name), $1)
            ) DESC LIMIT $2"""
                if not fund_type
                else """ ORDER BY GREATEST(
                similarity(fund_code, $1),
                similarity(fund_name, $1),
                similarity(COALESCE(fund_name_short, fund_name), $1)
            ) DESC LIMIT $3"""
            )
            params.append(limit)

            rows = await Database.fetch_all(sql, *params)
            return [self._row_to_model(dict(row)) for row in rows]
        except Exception as e:
            logger.error(f"Failed to search funds: {e}")
            return []

    def _row_to_model(self, row: dict) -> Fund:
        extra_raw = row.get("extra")
        if isinstance(extra_raw, str):
            extra = json.loads(extra_raw) if extra_raw else {}
        else:
            extra = extra_raw or {}

        invest_type_raw = row.get("invest_type")
        invest_type = InvestType(invest_type_raw) if invest_type_raw else None

        return Fund(
            code=row["fund_code"],
            name=row["fund_name"],
            name_short=row.get("fund_name_short"),
            fund_type=FundType(row["fund_type"]),
            market=Market(row["market"]),
            invest_type=invest_type,
            management_fee=float(row["management_fee"]) if row.get("management_fee") else None,
            custody_fee=float(row["custody_fee"]) if row.get("custody_fee") else None,
            fund_company=row.get("fund_company"),
            tracking_index=row.get("tracking_index"),
            inception_date=row.get("inception_date"),
            listing_date=row.get("listing_date"),
            is_active=row.get("is_active", True),
            extra=extra,
        )


fund_store = FundStore()
