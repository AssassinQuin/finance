"""Fund scraper using AKShare (V5: 输出 AssetMaster，写入 assets 表 FUND 行)."""

import asyncio
from decimal import InvalidOperation
from typing import Any

from ...core.models import AssetMaster, AssetType, FundType, InvestType, Market
from ...utils.logger import get_logger
from .base import BaseScraper, ScraperResult

logger = get_logger("fcli.scraper.fund")

# fund-update 来源标记：assets 表 FUND 行月度刷新判断只认这个 source
FUND_SOURCE = "fund-update"


class FundScraper(BaseScraper[AssetMaster]):
    """Scraper for fund data using AKShare.

    基金细分（INDEX/ETF/FUND）与专有字段放 extra：
    extra = {"fund_type", "invest_type", "management_fee", "custody_fee",
             "fund_company", "tracking_index", "name_short"}
    """

    def __init__(self):
        super().__init__()

    @property
    def source_name(self) -> str:
        return "AKShare"

    async def fetch(self) -> Any:
        return await self.scrape_funds(None)

    def parse(self, raw_data: Any) -> list[AssetMaster]:
        if isinstance(raw_data, ScraperResult) and raw_data.success:
            return raw_data.data
        return []

    async def scrape_funds(self, fund_type: FundType | None = None) -> ScraperResult[AssetMaster]:
        """Scrape funds by type."""
        try:
            if fund_type == FundType.INDEX:
                return await self._scrape_index_funds()
            elif fund_type == FundType.ETF:
                return await self._scrape_etf_funds()
            elif fund_type == FundType.FUND:
                return await self._scrape_off_exchange_funds()
            else:
                all_funds: list[AssetMaster] = []

                result = await self._scrape_index_funds()
                if result.success and result.data:
                    all_funds.extend(result.data)

                result = await self._scrape_etf_funds()
                if result.success and result.data:
                    all_funds.extend(result.data)

                result = await self._scrape_off_exchange_funds()
                if result.success and result.data:
                    all_funds.extend(result.data)

                return ScraperResult(success=True, data=all_funds, source="AKShare")
        except Exception as e:
            logger.error(f"Failed to scrape funds: {e}")
            return ScraperResult(success=False, source="AKShare", error_message=str(e))

    async def _scrape_index_funds(self) -> ScraperResult[AssetMaster]:
        """Scrape index funds from AKShare."""
        try:
            import akshare as ak

            df = await asyncio.to_thread(ak.fund_info_index_em)

            funds = []
            for _, row in df.iterrows():
                try:
                    extra: dict[str, Any] = {"fund_type": FundType.INDEX.value}
                    invest_type = self._parse_invest_type(row.get("跟踪方式"))
                    if invest_type:
                        extra["invest_type"] = invest_type.value
                    tracking_index = str(row.get("跟踪标的", "")) or None
                    if tracking_index:
                        extra["tracking_index"] = tracking_index
                    fee = self._parse_fee(row.get("手续费"))
                    if fee is not None:
                        extra["management_fee"] = fee

                    funds.append(
                        AssetMaster(
                            code=str(row.get("基金代码", "")),
                            name=str(row.get("基金名称", "")),
                            asset_type=AssetType.FUND,
                            market=Market.CN,
                            extra=extra,
                            source=FUND_SOURCE,
                        )
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse index fund row: {e}")
                    continue

            return ScraperResult(success=True, data=funds, source="AKShare-Index")
        except Exception as e:
            logger.error(f"Failed to scrape index funds: {e}")
            return ScraperResult(success=False, source="AKShare-Index", error_message=str(e))

    async def _scrape_etf_funds(self) -> ScraperResult[AssetMaster]:
        """Scrape ETF funds from AKShare."""
        try:
            import akshare as ak

            df = await asyncio.to_thread(ak.fund_etf_spot_em)

            funds = []
            for _, row in df.iterrows():
                try:
                    funds.append(
                        AssetMaster(
                            code=str(row.get("代码", "")),
                            name=str(row.get("名称", "")),
                            asset_type=AssetType.FUND,
                            market=Market.CN,
                            extra={"fund_type": FundType.ETF.value},
                            source=FUND_SOURCE,
                        )
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse ETF row: {e}")
                    continue

            return ScraperResult(success=True, data=funds, source="AKShare-ETF")
        except Exception as e:
            logger.error(f"Failed to scrape ETF funds: {e}")
            return ScraperResult(success=False, source="AKShare-ETF", error_message=str(e))

    async def _scrape_off_exchange_funds(self) -> ScraperResult[AssetMaster]:
        """Scrape off-exchange funds from AKShare."""
        try:
            import akshare as ak

            df = await asyncio.to_thread(ak.fund_name_em)

            funds = []
            for _, row in df.iterrows():
                try:
                    funds.append(
                        AssetMaster(
                            code=str(row.get("基金代码", "")),
                            name=str(row.get("基金简称", "")),
                            asset_type=AssetType.FUND,
                            market=Market.CN,
                            extra={"fund_type": FundType.FUND.value},
                            source=FUND_SOURCE,
                        )
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse fund row: {e}")
                    continue

            return ScraperResult(success=True, data=funds, source="AKShare-OffExchange")
        except Exception as e:
            logger.error(f"Failed to scrape off-exchange funds: {e}")
            return ScraperResult(success=False, source="AKShare-OffExchange", error_message=str(e))

    def _parse_invest_type(self, value: Any) -> InvestType | None:
        """Parse invest type from string."""
        if not value:
            return None

        value_str = str(value).strip()
        if "被动" in value_str or "指数" in value_str:
            return InvestType.PASSIVE
        elif "增强" in value_str:
            return InvestType.ENHANCED
        elif "主动" in value_str:
            return InvestType.ACTIVE
        return None

    def _parse_fee(self, value: Any) -> float | None:
        """Parse fee percentage from string（存 extra JSONB，用 float）."""
        if not value:
            return None

        from decimal import Decimal

        try:
            value_str = str(value).replace("%", "").strip()
            return float(Decimal(value_str))
        except (ValueError, InvalidOperation):
            return None
