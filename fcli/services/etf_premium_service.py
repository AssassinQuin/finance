"""Service for updating ETF premium/discount history."""

from datetime import date

from dateutil.relativedelta import relativedelta

from fcli.core.models.asset import Asset, AssetType, Market
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.core.stores.etf_premium import ETFPremiumStore
from fcli.services.scrapers.etf_premium_scraper import ETFPremiumScraper, gather_premium_history
from fcli.utils.logger import get_logger
from fcli.utils.time_util import now_for_market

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

        await self._store.ensure_schema()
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
