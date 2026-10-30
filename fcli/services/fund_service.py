"""Fund service for data management (V5: 基金行写 assets 表，source='fund-update')."""

from datetime import datetime, timezone

from dateutil.relativedelta import relativedelta

from ..core.models import AssetMaster, FundType
from ..core.stores.asset import AssetsStore
from ..utils.logger import get_logger
from .scrapers.fund_scraper import FundScraper

logger = get_logger("fcli.fund")


class FundService:
    """Service for fund data operations（assets 表 FUND 行）."""

    def __init__(
        self,
        assets_store: AssetsStore,
        fund_scraper: FundScraper | None = None,
    ):
        self._store = assets_store
        self.scraper = fund_scraper or FundScraper()

    async def needs_monthly_update(self) -> bool:
        if not self._store.is_enabled:
            return False

        try:
            last_update = await self._store.get_last_fund_update_time()
            if not last_update:
                return True

            # updated_at 是 TIMESTAMPTZ（tz-aware），用 aware now 比较
            now = datetime.now(timezone.utc)
            threshold = now - relativedelta(months=1)
            return last_update < threshold
        except Exception as e:
            logger.error(f"Failed to check update status: {e}")
            return True

    async def update_fund_data(self, fund_type: str | None = None, force: bool = False) -> int:
        """Update fund data from AKShare into assets (FUND rows)."""
        if not force and not await self.needs_monthly_update():
            logger.info("Fund data is up to date (monthly check)")
            return 0

        type_enum = None
        if fund_type:
            type_enum = FundType(fund_type.upper())

        result = await self.scraper.scrape_funds(type_enum)

        if not result.success:
            logger.error(f"Failed to scrape fund data: {result.error_message}")
            return 0

        funds = result.data
        if not funds:
            logger.warning("No funds scraped")
            return 0

        saved_count = await self._store.upsert_batch(funds)
        logger.info(f"Saved {saved_count} funds to assets")

        return saved_count

    async def get_by_code(self, code: str) -> AssetMaster | None:
        return await self._store.get_fund(code)
