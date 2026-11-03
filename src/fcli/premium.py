"""ETF 折溢价域：service + store 合并（抓取对齐在 kline.py）。"""

from __future__ import annotations

from datetime import date

from dateutil.relativedelta import relativedelta

from fcli import db
from fcli.kline import ETFPremiumScraper
from fcli.logger import get_logger
from fcli.models import Asset, AssetType, ETFPremiumHistory, Market
from fcli.times import now_for_market

logger = get_logger(__name__)


def percentile_rank(value: float, values: list[float]) -> float | None:
    """CDF 语义百分位：P(历史值 <= value)，含当日自身；空序列返回 None。

    当日为历史最高 → 100%；当日为最低 → 接近 1/n。
    """
    if not values:
        return None
    below = sum(1 for v in values if v <= value)
    return below / len(values) * 100


def _window(latest_rate: float, rows: list) -> dict:
    return {
        "percentile": percentile_rank(latest_rate, [r.premium_rate for r in rows]),
        "n": len(rows),
    }


DEFAULT_ETF_PREMIUM_CODES = ["159659", "159612"]


class ETFPremiumService:
    """Fetch, calculate, and persist ETF premium/discount history."""

    def __init__(
        self,
        store: ETFPremiumStore,
        scraper: ETFPremiumScraper,
        default_codes: list[str] | None = None,
    ):
        self._store = store
        self._scraper = scraper
        self._default_codes = default_codes or DEFAULT_ETF_PREMIUM_CODES.copy()
        self.last_save_succeeded = False

    async def update_history(
        self,
        codes: list[str] | None = None,
        start_date: date | None = None,
    ) -> list[ETFPremiumHistory]:
        """Fetch histories and upsert them into PostgreSQL."""
        selected_codes = codes or self._default_codes
        self.last_save_succeeded = False
        begin_date = start_date or now_for_market(Market.CN).date().replace(month=1, day=1)
        records = await gather_premium_history(self._scraper, selected_codes, begin_date)
        if not records:
            logger.warning(f"No ETF premium records fetched: {selected_codes}")
            return []

        records.sort(key=lambda record: (record.trade_date, record.etf_code))
        self.last_save_succeeded = await self._store.save_history(records)
        if not self.last_save_succeeded:
            logger.error(f"ETF premium history was not fully saved: {selected_codes}")
        return records

    async def get_history(self, codes: list[str] | None = None, limit: int = 500) -> list[ETFPremiumHistory]:
        return await self._store.get_history(codes or self._default_codes, limit=limit)

    async def get_latest(self, codes: list[str]) -> list[ETFPremiumHistory]:
        """每只 ETF 的最新折溢价记录（行情表"溢价"列数据源）。"""
        if not codes:
            return []
        return await self._store.get_latest(codes)

    async def get_series(self, code: str, limit: int = 20000) -> list[ETFPremiumHistory]:
        """单只 ETF 的折溢价序列（百分位/分析用公共入口）。"""
        return await self._store.get_history([code], limit=limit)

    @property
    def nav_source(self) -> FundNavQuoteSource:
        """共享的净值源（kline 对齐 + 基准净值查询公共入口）。"""
        return self._scraper._fund_nav_source

    @property
    def scraper(self) -> ETFPremiumScraper:
        """K 线抓取器（history 域回填复用）。"""
        return self._scraper

    async def get_percentile_stats(self, codes: list[str]) -> dict[str, dict]:
        """当日溢价率在 今年/近3年/历史 三窗口的百分位。

        Returns:
            {code: {etf_code, etf_name, latest_date, latest_rate,
                    ytd: {percentile, n}, three_year: {percentile, n}, all: {percentile, n}}}
        """
        if not codes:
            return {}
        records = await self._store.get_history(codes, limit=5000)
        by_code: dict[str, list[ETFPremiumHistory]] = {}
        for r in records:
            by_code.setdefault(r.etf_code, []).append(r)

        today = date.today()
        ytd_start = date(today.year, 1, 1)
        three_year_start = today - relativedelta(years=3)

        stats: dict[str, dict] = {}
        for code in codes:
            rows = by_code.get(code, [])
            if not rows:
                continue
            rows.sort(key=lambda r: r.trade_date)
            latest = rows[-1]
            stats[code] = {
                "etf_code": code,
                "etf_name": latest.etf_name,
                "latest_date": latest.trade_date,
                "latest_rate": latest.premium_rate,
                "ytd": _window(latest.premium_rate, [r for r in rows if r.trade_date >= ytd_start]),
                "three_year": _window(latest.premium_rate, [r for r in rows if r.trade_date >= three_year_start]),
                "all": _window(latest.premium_rate, rows),
            }
        return stats

    def _build_asset(self, code: str) -> Asset:
        return Asset(
            code=code,
            api_code=code,
            name=code,
            market=Market.CN,
            type=AssetType.FUND,
        )


# ── ETFPremiumStore（原 core/stores/etf_premium.py）──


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


async def gather_premium_history(
    scraper: ETFPremiumScraper,
    codes: list[str],
    start_date: date | None,
) -> list[ETFPremiumHistory]:
    """Fetch ETF histories sequentially to avoid source rate limits.

    单只失败（限流/源抖动）记 error 并继续——批量场景一只挂不应全军覆没；
    全部失败才 raise（调用方走"未获取到记录"路径）。
    """
    records: list[ETFPremiumHistory] = []
    failed: list[str] = []
    for code in codes:
        try:
            records.extend(await scraper.fetch_history(code, start_date=start_date))
        except Exception as exc:
            logger.error(f"premium history failed for {code}: {exc}")
            failed.append(code)
    if failed and not records:
        raise RuntimeError(f"premium history failed for all codes: {failed}")
    if failed:
        logger.warning(f"premium history partial failure, skipped: {failed}")
    return records


# ── 模块级单例 ──
from fcli.http import http_client  # noqa: E402
from fcli.sources.fund_nav import FundNavQuoteSource  # noqa: E402

_fund_nav = FundNavQuoteSource(http_client=http_client)
premium_service = ETFPremiumService(
    store=ETFPremiumStore(),
    scraper=ETFPremiumScraper(http_client=http_client, fund_nav_source=_fund_nav),
)


# ── v6：premium 默认 codes = watchlist 中的场内 ETF ──
from fcli.codemap import code_mapper  # noqa: E402
from fcli.watchlist import watchlist_service  # noqa: E402


async def default_codes() -> list[str]:
    """watchlist 中 type==FUND 且场内（is_likely_listed）的 code；空返回 []。"""
    assets = await watchlist_service.list_assets()
    return [a.code for a in assets if a.type == AssetType.FUND and code_mapper.is_likely_listed(a.code)]
