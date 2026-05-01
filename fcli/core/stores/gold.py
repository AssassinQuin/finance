"""Gold reserves store - PostgreSQL flat table implementation."""

from datetime import date

from dateutil.relativedelta import relativedelta

from ...utils.time_util import MONTH_FORMAT, utcnow
from ..database import Database
from ..models.base import SOURCE_IMF
from ..models.gold import GoldReserve
from .base import BaseStore


class GoldReserveStore(BaseStore[GoldReserve]):
    """Store for gold reserve data using flat gold_reserves table."""

    def _row_to_model(self, row) -> GoldReserve:
        d = dict(row)
        return GoldReserve(
            country_code=d["country_code"],
            country_name=d["country_name"],
            amount_tonnes=float(d["gold_tonnes"]) if d["gold_tonnes"] else 0.0,
            report_date=d.get("data_date") or d.get("report_date"),
            fetch_time=d.get("fetched_at"),
            data_source=d.get("data_source", ""),
        )

    async def save(self, data: GoldReserve) -> bool:
        return await self._safe_execute(
            """
            INSERT INTO gold_reserves (country_code, country_name, gold_tonnes, report_date, data_source, fetched_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (country_code, report_date) DO UPDATE SET
                gold_tonnes = EXCLUDED.gold_tonnes,
                fetched_at = EXCLUDED.fetched_at
            """,
            data.country_code,
            data.country_name,
            data.amount_tonnes,
            data.report_date or date.today(),
            data.data_source or SOURCE_IMF,
            utcnow(),
            error_msg=f"Failed to save gold reserve {data.country_code}",
        )

    async def save_many(self, data_list: list[GoldReserve]) -> int:
        return await self.save_batch(data_list)

    async def save_batch(self, data_list: list[GoldReserve]) -> int:
        if not data_list:
            return 0
        args_list = [
            (
                d.country_code,
                d.country_name,
                d.amount_tonnes,
                d.report_date or date.today(),
                d.data_source or SOURCE_IMF,
                utcnow(),
            )
            for d in data_list
        ]
        return await self._safe_execute_many(
            """
            INSERT INTO gold_reserves (country_code, country_name, gold_tonnes, report_date, data_source, fetched_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (country_code, report_date) DO UPDATE SET
                gold_tonnes = EXCLUDED.gold_tonnes,
                fetched_at = EXCLUDED.fetched_at
            """,
            args_list,
            error_msg=f"Failed to save {len(data_list)} gold reserves",
        )

    async def get_latest(self, country_code: str | None = None) -> GoldReserve | None:
        if country_code:
            return await self._fetch_one(
                """
                SELECT id, country_code, country_name, gold_tonnes,
                       report_date as data_date, fetched_at, data_source
                FROM gold_reserves
                WHERE country_code = $1
                ORDER BY report_date DESC
                LIMIT 1
                """,
                country_code,
            )
        return await self._fetch_one(
            """
            SELECT id, country_code, country_name, gold_tonnes,
                   report_date as data_date, fetched_at, data_source
            FROM gold_reserves
            ORDER BY report_date DESC
            LIMIT 1
            """
        )

    async def get_by_date(self, data_date: date, country_code: str | None = None) -> GoldReserve | None:
        if country_code:
            return await self._fetch_one(
                """
                SELECT id, country_code, country_name, gold_tonnes,
                       report_date as data_date, fetched_at, data_source
                FROM gold_reserves
                WHERE country_code = $1 AND report_date = $2
                """,
                country_code,
                data_date,
            )
        return await self._fetch_one(
            """
            SELECT id, country_code, country_name, gold_tonnes,
                   report_date as data_date, fetched_at, data_source
            FROM gold_reserves
            WHERE report_date = $1
            ORDER BY gold_tonnes DESC
            LIMIT 1
            """,
            data_date,
        )

    async def get_all_by_date(self, data_date: date) -> list[GoldReserve]:
        return await self._fetch_all(
            """
            SELECT id, country_code, country_name, gold_tonnes,
                   report_date as data_date, fetched_at, data_source
            FROM gold_reserves
            WHERE report_date = $1
            ORDER BY gold_tonnes DESC
            """,
            data_date,
        )

    async def get_latest_date(self) -> date | None:
        row = await self._fetch_raw_one("SELECT MAX(report_date) as max_date FROM gold_reserves")
        return row["max_date"] if row and row["max_date"] else None

    async def get_all_latest_dates(self) -> dict[str, date]:
        rows = await self._fetch_raw_all(
            "SELECT country_code, MAX(report_date) as latest_date FROM gold_reserves GROUP BY country_code"
        )
        return {row["country_code"]: row["latest_date"] for row in rows}

    async def get_latest_with_stats(self, min_date: date | None = None) -> list[dict]:
        if not Database.is_enabled():
            return []

        min_report_date = min_date or (date.today() + relativedelta(months=-6))

        rows = await Database.fetch_all(
            """
            WITH latest AS (
                SELECT DISTINCT ON (country_code)
                    country_code, country_name,
                    gold_tonnes, report_date, data_source
                FROM gold_reserves
                WHERE report_date >= $1
                ORDER BY country_code, report_date DESC
            ),
            yoy AS (
                SELECT l.*,
                    l.gold_tonnes - h_yoy.gold_tonnes as yoy_change
                FROM latest l
                LEFT JOIN LATERAL (
                    SELECT gold_tonnes FROM gold_reserves
                    WHERE country_code = l.country_code
                      AND report_date <= l.report_date - INTERVAL '1 year'
                    ORDER BY report_date DESC LIMIT 1
                ) h_yoy ON true
            ),
            ytd AS (
                SELECT y.*,
                    y.gold_tonnes - h_ytd.gold_tonnes as ytd_change
                FROM yoy y
                LEFT JOIN LATERAL (
                    SELECT gold_tonnes FROM gold_reserves
                    WHERE country_code = y.country_code
                      AND report_date >= DATE_TRUNC('year', y.report_date)
                    ORDER BY report_date ASC LIMIT 1
                ) h_ytd ON true
            ),
            trend AS (
                SELECT
                    yd.country_code, yd.country_name,
                    yd.gold_tonnes, yd.report_date, yd.data_source,
                    yd.yoy_change, yd.ytd_change,
                    REGR_SLOPE(f.gold_tonnes, EXTRACT(epoch FROM f.report_date) / 2592000.0) as monthly_trend,
                    REGR_R2(f.gold_tonnes, EXTRACT(epoch FROM f.report_date) / 2592000.0) as trend_r2,
                    COUNT(*) as data_points
                FROM ytd yd
                JOIN gold_reserves f ON f.country_code = yd.country_code
                    AND f.report_date >= yd.report_date - INTERVAL '3 years'
                    AND f.report_date <= yd.report_date
                GROUP BY yd.country_code, yd.country_name,
                         yd.gold_tonnes, yd.report_date, yd.data_source,
                         yd.yoy_change, yd.ytd_change
            )
            SELECT
                country_code, country_name, gold_tonnes, report_date,
                data_source, yoy_change, ytd_change,
                monthly_trend, trend_r2, data_points
            FROM trend
            WHERE report_date >= $2
            ORDER BY gold_tonnes DESC
            """,
            min_report_date,
            min_report_date,
        )

        return [dict(row) for row in rows]

    async def get_country_history(self, country_code: str, days: int = 365) -> list[GoldReserve]:
        return await self._fetch_all(
            """
            SELECT id, country_code, country_name, gold_tonnes,
                   report_date as data_date, fetched_at, data_source
            FROM gold_reserves
            WHERE country_code = $2
              AND report_date >= CURRENT_DATE - ($1 || ' days')::interval
            ORDER BY report_date DESC
            """,
            days,
            country_code,
        )

    async def get_top_countries_history(self, top_n: int = 5, months: int = 36) -> dict[str, list[dict]]:
        if not Database.is_enabled():
            return {}

        latest = await Database.fetch_all(
            """
            SELECT DISTINCT ON (country_code)
                country_code, country_name, gold_tonnes
            FROM gold_reserves
            ORDER BY country_code, report_date DESC
            """
        )

        top_countries = sorted(latest, key=lambda x: x["gold_tonnes"] or 0, reverse=True)[:top_n]
        if not top_countries:
            return {}

        country_codes = [row["country_code"] for row in top_countries]
        code_to_name = {row["country_code"]: row["country_name"] for row in top_countries}

        placeholders = ", ".join(f"${i + 2}" for i in range(len(country_codes)))
        rows = await Database.fetch_all(
            f"""
            SELECT country_code, gold_tonnes, report_date
            FROM gold_reserves
            WHERE country_code IN ({placeholders})
              AND report_date >= CURRENT_DATE - ($1 || ' months')::interval
            ORDER BY country_code, report_date ASC
            """,
            str(months),
            *country_codes,
        )

        result: dict[str, list[dict]] = {}
        for row in rows:
            code = row["country_code"]
            if code not in result:
                result[code] = []
            result[code].append(
                {
                    "date": row["report_date"].strftime(MONTH_FORMAT) if row["report_date"] else "",
                    "amount": float(row["gold_tonnes"]) if row["gold_tonnes"] else 0.0,
                    "country_name": code_to_name.get(code, ""),
                }
            )

        return result


GoldStore = GoldReserveStore
gold_reserve_store = GoldReserveStore()
