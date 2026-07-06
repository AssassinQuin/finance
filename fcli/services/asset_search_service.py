"""AssetSearchService —— 统一资产搜索编排层。

职责（design.md §5.1）：
1. **search**: DB 优先（>=3 条直返回）→ DB 不足触发 eastmoney suggest 兜底 → 回写 DB → 重查
2. **refresh_master**: 全量刷新 asset_master（A股/港股/美股 + 全球指数 + funds 镜像），
   单市场失败不阻塞其他（R12 显性化：返回 {target: rows_or_minus_1}）
3. **sync_fund_mirror**: 把 funds 表镜像到 asset_master（委托 store.mirror_funds）

依赖通过 constructor 注入（DI）：
- ``asset_master_store``: AssetMasterStore（S1 已建）
- ``akshare_scraper``: 已存在的 AkShareScraper 实例（S2 会扩展出 scrape_cn_stocks 等方法）
- ``suggest_source``: EastmoneySuggestSource（S2 会建，可选 —— None 时跳过兜底）
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.models import AssetMaster
from ..core.models.base import AssetType, Market
from ..core.stores.asset_master import AssetMasterStore
from ..utils.logger import get_logger
from .scrapers.akshare_scraper import AkShareScraper

if TYPE_CHECKING:
    # Forward-only import: EastmoneySuggestSource 由 S2 创建。
    # 在运行时为 None 也不影响本模块导入（DI 通过 constructor 注入）。
    from .scrapers.eastmoney_suggest_source import EastmoneySuggestSource

logger = get_logger("fcli.asset_search")


class AssetSearchService:
    """统一资产搜索服务（DB 优先 → eastmoney suggest 兜底 → 回写 DB）。

    也提供全量刷新（refresh_master）和 funds 镜像同步（sync_fund_mirror）。
    """

    def __init__(
        self,
        asset_master_store: AssetMasterStore,
        akshare_scraper: AkShareScraper,
        suggest_source: EastmoneySuggestSource | None = None,
    ):
        self._store = asset_master_store
        self._scraper = akshare_scraper
        self._suggest = suggest_source

    # -----------------------------------------------------------------
    # 搜索
    # -----------------------------------------------------------------

    async def search(
        self,
        query: str,
        asset_types: list[AssetType] | None = None,
        markets: list[Market] | None = None,
        limit: int = 30,
    ) -> list[AssetMaster]:
        """统一搜索入口（design.md §5.1）。

        Flow:
            1. DB 命中 (>=3 条) → 直接返回
            2. DB 不足 → 触发 suggest 兜底
            3. suggest 结果回写 DB
            4. 合并后重新查询，保证排序一致

        suggest 兜底失败不抛错，仅 logger.warning（R12：不静默吞错，
        但也不阻塞主搜索 —— DB 已有部分结果可返回）。
        """
        results = await self._store.search(query, asset_types, markets, limit)

        # 命中足够或无 suggest 兜底源 → 直接返回
        if len(results) >= 3 or self._suggest is None:
            return results

        # DB 不足，尝试 suggest 兜底
        try:
            suggest_results = await self._suggest.suggest(query, limit=limit)
        except Exception as e:
            logger.warning(f"eastmoney suggest failed for {query!r}: {e}")
            return results  # 不阻塞主流程

        if not suggest_results:
            return results

        # 回写 DB（增量 upsert）
        try:
            upserted = await self._store.upsert_batch(suggest_results)
            logger.info(f"suggest fallback: upserted {upserted} rows for query={query!r}")
        except Exception as e:
            logger.warning(f"suggest fallback upsert failed for {query!r}: {e}")
            return results

        # 重新查询，保证 5 层评分排序一致（avoid 手工 merge）
        return await self._store.search(query, asset_types, markets, limit)

    # -----------------------------------------------------------------
    # 全量刷新
    # -----------------------------------------------------------------

    async def refresh_master(self, markets: list[Market] | None = None) -> dict[str, int]:
        """全量刷新 asset_master（A股/港股/美股股票 + 全球指数 + funds 镜像）。

        Args:
            markets: 限定刷新市场；None 表示全部 (CN/HK/US)。指数和 funds 镜像
                     不受 markets 过滤（始终全量执行）。

        Returns:
            ``{target_name: rows_synced}``；失败目标值为 -1（R12 显性化）。
            单目标失败不阻塞其他目标。
        """
        target_markets = markets if markets is not None else [Market.CN, Market.HK, Market.US]
        result: dict[str, int] = {}

        # 1. 股票（按市场）
        market_scrapers: dict[Market, tuple[str, str]] = {
            Market.CN: ("cn_stocks", "scrape_cn_stocks"),
            Market.HK: ("hk_stocks", "scrape_hk_stocks"),
            Market.US: ("us_stocks", "scrape_us_stocks"),
        }
        for market in target_markets:
            if market not in market_scrapers:
                continue
            label, method_name = market_scrapers[market]
            result[label] = await self._refresh_one(method_name, label)

        # 2. A股市场指数 + 全球指数（指数不受 markets 过滤）
        result["cn_indices"] = await self._refresh_one("scrape_cn_indices", "cn_indices")
        result["global_indices"] = await self._refresh_one("scrape_global_indices", "global_indices")

        # 3. funds 表镜像
        try:
            result["funds_mirror"] = await self.sync_fund_mirror()
        except Exception as e:
            logger.error(f"funds_mirror failed: {e}")
            result["funds_mirror"] = -1

        return result

    async def _refresh_one(self, method_name: str, label: str) -> int:
        """调用 scraper 的单个 scrape_xxx 方法并 upsert_batch，失败返回 -1。"""
        method = getattr(self._scraper, method_name, None)
        if method is None or not callable(method):
            logger.error(f"scraper has no method {method_name} (label={label})")
            return -1
        try:
            assets = await method()
        except Exception as e:
            logger.error(f"{label}: scrape failed: {e}")
            return -1

        if not assets:
            logger.warning(f"{label}: scraper returned 0 rows")
            return 0

        try:
            count = await self._store.upsert_batch(assets)
            logger.info(f"{label}: upserted {count} rows")
            return count
        except Exception as e:
            logger.error(f"{label}: upsert_batch failed: {e}")
            return -1

    # -----------------------------------------------------------------
    # funds 表镜像
    # -----------------------------------------------------------------

    async def sync_fund_mirror(self) -> int:
        """委托 store.mirror_funds() —— 从 funds 表批量同步 FUND 镜像行。"""
        return await self._store.mirror_funds()
