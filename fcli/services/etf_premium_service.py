"""Service for updating ETF premium/discount history."""

from datetime import date

from fcli.core.models.asset import Asset, AssetType, Market
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.core.stores.etf_premium import ETFPremiumStore
from fcli.services.scrapers.etf_premium_scraper import ETFPremiumScraper, gather_premium_history
from fcli.utils.logger import get_logger
from fcli.utils.time_util import now_for_market

logger = get_logger(__name__)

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

    def _build_asset(self, code: str) -> Asset:
        return Asset(
            code=code,
            api_code=code,
            name=code,
            market=Market.CN,
            type=AssetType.FUND,
        )
