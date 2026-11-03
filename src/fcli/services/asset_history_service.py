"""AssetHistoryService —— 自选资产历史价格/净值记录（卖点分析底料）.

写入路径（spec: 用户 2026-10-31 需求）：
1. market history 回填：场外=pingzhongdata 净值全史；场内/指数=双源日 K 收盘
2. run.py 行情快照：当日价 upsert（同日覆盖，market history 后跑修正为真收盘）

映射规则：
- 场外基金 ESTIMATE（盘中估值）不入库——估值≠净值，分析序列只收真实净值/收盘
- 场外基金 DAILY_NAV → nav 点；场内/指数 REALTIME → close 快照点
"""

from datetime import date

from ..core.code_mapper import code_mapper
from ..core.models import Asset, AssetType, DataKind, Quote
from ..core.models.asset_price import AssetPricePoint
from ..core.stores.asset_price_history import AssetPriceHistoryStore
from ..utils.logger import get_logger
from .scrapers.etf_premium_scraper import ETFPremiumScraper
from .scrapers.fund_nav_quote_source import FundNavQuoteSource

logger = get_logger(__name__)


class AssetHistoryService:
    """自选资产历史序列记录器."""

    def __init__(
        self,
        store: AssetPriceHistoryStore,
        fund_nav_source: FundNavQuoteSource,
        kline_scraper: ETFPremiumScraper,
    ):
        self._store = store
        self._fund_nav_source = fund_nav_source
        self._kline_scraper = kline_scraper

    async def record_from_quotes(self, quotes: list[Quote]) -> int:
        """行情快照落库：返回写入点数（0 = 无可记录）。"""
        points: list[AssetPricePoint] = []
        today = date.today()
        for q in quotes:
            if q.price <= 0:
                continue
            if q.data_kind is DataKind.DAILY_NAV:
                points.append(
                    AssetPricePoint(code=q.code, trade_date=today, price=q.price, data_kind="nav", source="quote")
                )
            elif q.data_kind is DataKind.REALTIME:
                points.append(
                    AssetPricePoint(code=q.code, trade_date=today, price=q.price, data_kind="close", source="quote")
                )
            # ESTIMATE 不入库：估值非净值，污染分析序列
        if not points:
            return 0
        return await self._store.upsert_batch(points)

    async def backfill(self, assets: list[Asset], since: date | None = None) -> dict[str, int]:
        """全量回填：返回 {code: 落库行数}，失败为 -1（R12 显性化，单只失败不阻塞）。"""
        result: dict[str, int] = {}
        for asset in assets:
            try:
                if asset.type == AssetType.FUND and not code_mapper.is_likely_listed(asset.code):
                    result[asset.code] = await self._backfill_nav(asset, since)
                else:
                    result[asset.code] = await self._backfill_kline(asset, since)
            except Exception as e:
                # 163806 类边界：场内段代码实为场外基金 → K 线无数据，回退净值源
                if asset.type == AssetType.FUND:
                    logger.warning(f"kline backfill failed for {asset.code} ({e}); retry via nav history")
                    try:
                        result[asset.code] = await self._backfill_nav(asset, since)
                        continue
                    except Exception as e2:
                        e = e2
                logger.warning(f"backfill failed for {asset.code}: {e}")
                result[asset.code] = -1
        return result

    async def _backfill_nav(self, asset: Asset, since: date | None) -> int:
        history = await self._fund_nav_source.fetch_nav_history(asset, start_date=since)
        points = [
            AssetPricePoint(code=asset.code, trade_date=p.date, price=p.nav, data_kind="nav", source="pingzhongdata")
            for p in history
            if p.nav > 0
        ]
        return await self._store.upsert_batch(points)

    async def _backfill_kline(self, asset: Asset, since: date | None) -> int:
        begin = since or date(date.today().year - 3, 1, 1)
        _name, prices = await self._kline_scraper.fetch_daily_close(asset.code, asset, begin, date.today())
        points = [
            AssetPricePoint(code=asset.code, trade_date=d, price=p, data_kind="close", source="kline")
            for d, p in sorted(prices.items())
            if p > 0
        ]
        return await self._store.upsert_batch(points)

    async def summary(self, codes: list[str]) -> list[dict]:
        """每只资产的行数与日期范围。"""
        return await self._store.get_summary(codes)
