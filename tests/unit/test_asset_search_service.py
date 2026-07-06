"""Unit tests for AssetSearchService.

覆盖（design.md §5.1 + spec §5）：
- search: DB 命中 >=3 不触发 suggest
- search: DB 命中 <3 触发 suggest + upsert_batch + 重查
- search: suggest 抛异常不向上抛，返回 DB 原结果
- refresh_master: 单市场失败返回 -1，其他正常
- sync_fund_mirror: 委托 store.mirror_funds()

store / scraper / suggest_source 全部用 AsyncMock 注入（不依赖真实 DB / akshare / 网络）。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import AssetMaster
from fcli.core.models.base import AssetType, Market
from fcli.services.asset_search_service import AssetSearchService


def _make_asset(
    code: str,
    name: str,
    market: Market = Market.CN,
    asset_type: AssetType = AssetType.STOCK,
) -> AssetMaster:
    return AssetMaster(
        code=code,
        name=name,
        market=market,
        asset_type=asset_type,
        source="test",
        updated_at=datetime(2026, 7, 2, 0, 0, 0),
    )


def _mock_store() -> MagicMock:
    """AssetMasterStore mock —— 所有 async 方法返回 AsyncMock。"""
    store = MagicMock()
    store.search = AsyncMock()
    store.upsert_batch = AsyncMock(return_value=0)
    store.mirror_funds = AsyncMock(return_value=0)
    return store


def _mock_scraper() -> MagicMock:
    """AkShareScraper mock —— scrape_* 方法为 AsyncMock。"""
    scraper = MagicMock()
    scraper.scrape_cn_stocks = AsyncMock(return_value=[])
    scraper.scrape_hk_stocks = AsyncMock(return_value=[])
    scraper.scrape_us_stocks = AsyncMock(return_value=[])
    scraper.scrape_cn_indices = AsyncMock(return_value=[])
    scraper.scrape_global_indices = AsyncMock(return_value=[])
    return scraper


# ---------------------------------------------------------------------------
# search()
# ---------------------------------------------------------------------------


class TestSearchDbHit:
    async def test_search_db_hit_no_suggest(self):
        """DB 返回 >=3 条 → suggest 不会被调用。"""
        store = _mock_store()
        store.search.return_value = [
            _make_asset("600519", "贵州茅台"),
            _make_asset("000858", "五粮液"),
            _make_asset("000568", "泸州老窖"),
        ]
        suggest = MagicMock()
        suggest.suggest = AsyncMock()

        svc = AssetSearchService(
            asset_master_store=store,
            akshare_scraper=_mock_scraper(),
            suggest_source=suggest,
        )

        result = await svc.search("酒")

        assert len(result) == 3
        suggest.suggest.assert_not_called()
        store.upsert_batch.assert_not_called()
        # store.search 只被调用一次（DB 命中直接返回）
        assert store.search.call_count == 1


class TestSearchDbMiss:
    async def test_search_db_miss_triggers_suggest(self):
        """DB 返回 <3 条 → 调 suggest + upsert_batch + 重查 DB。"""
        # 第 1 次返回 0 条（触发兜底）；第 2 次返回 2 条（合并后）
        store = _mock_store()
        store.search.side_effect = [
            [],
            [_make_asset("600519", "贵州茅台"), _make_asset("000858", "五粮液")],
        ]
        suggest_results = [_make_asset("600519", "贵州茅台")]
        suggest = MagicMock()
        suggest.suggest = AsyncMock(return_value=suggest_results)

        svc = AssetSearchService(
            asset_master_store=store,
            akshare_scraper=_mock_scraper(),
            suggest_source=suggest,
        )

        result = await svc.search("茅台")

        # suggest 调用 1 次
        suggest.suggest.assert_called_once_with("茅台", limit=30)
        # upsert_batch 调用 1 次，参数是 suggest 结果
        store.upsert_batch.assert_called_once()
        assert store.upsert_batch.call_args[0][0] == suggest_results
        # store.search 调用 2 次（首次 DB miss + 回写后重查）
        assert store.search.call_count == 2
        # 最终返回重查结果
        assert len(result) == 2
        assert result[0].code == "600519"


class TestSearchSuggestFailure:
    async def test_search_suggest_failure_does_not_raise(self):
        """suggest 抛异常 → search 不抛错，返回 DB 原结果。"""
        store = _mock_store()
        db_results = [_make_asset("600519", "贵州茅台")]
        store.search.return_value = db_results
        suggest = MagicMock()
        suggest.suggest = AsyncMock(side_effect=RuntimeError("eastmoney 503"))

        svc = AssetSearchService(
            asset_master_store=store,
            akshare_scraper=_mock_scraper(),
            suggest_source=suggest,
        )

        # 不应抛错
        result = await svc.search("茅台")

        assert result == db_results
        # upsert_batch 没被调用（suggest 失败）
        store.upsert_batch.assert_not_called()

    async def test_search_no_suggest_source_skips_fallback(self):
        """suggest_source=None → 不调兜底，直接返回 DB 结果（即使 <3 条）。"""
        store = _mock_store()
        store.search.return_value = [_make_asset("600519", "贵州茅台")]

        svc = AssetSearchService(
            asset_master_store=store,
            akshare_scraper=_mock_scraper(),
            suggest_source=None,
        )

        result = await svc.search("茅台")
        assert len(result) == 1
        assert store.search.call_count == 1


# ---------------------------------------------------------------------------
# refresh_master()
# ---------------------------------------------------------------------------


class TestRefreshMaster:
    async def test_refresh_master_partial_failure(self):
        """一个市场 scraper 抛错 → 该项返回 -1，其他正常返回行数。"""
        store = _mock_store()
        store.upsert_batch.return_value = 100

        scraper = MagicMock()
        # CN 正常
        scraper.scrape_cn_stocks = AsyncMock(return_value=[_make_asset("600519", "贵州茅台", Market.CN)])
        # HK 失败
        scraper.scrape_hk_stocks = AsyncMock(side_effect=RuntimeError("hk net error"))
        # US 正常
        scraper.scrape_us_stocks = AsyncMock(return_value=[_make_asset("AAPL", "Apple Inc", Market.US)])
        scraper.scrape_cn_indices = AsyncMock(
            return_value=[_make_asset("000300", "沪深300", Market.CN, AssetType.INDEX)]
        )
        scraper.scrape_global_indices = AsyncMock(return_value=[])

        svc = AssetSearchService(asset_master_store=store, akshare_scraper=scraper)
        result = await svc.refresh_master()

        assert result["cn_stocks"] == 100
        assert result["hk_stocks"] == -1  # 失败项
        assert result["us_stocks"] == 100
        assert result["cn_indices"] == 100
        # global_indices scraper 返回空 → 0（不是 -1）
        assert result["global_indices"] == 0
        # funds_mirror 由 store.mirror_funds() 返回（mock 默认 0）
        assert result["funds_mirror"] == 0

    async def test_refresh_master_market_filter(self):
        """markets=[CN] → 只刷新 CN 股票，不调 HK/US。"""
        store = _mock_store()
        store.upsert_batch.return_value = 50

        scraper = MagicMock()
        scraper.scrape_cn_stocks = AsyncMock(return_value=[_make_asset("600519", "贵州茅台", Market.CN)])
        scraper.scrape_hk_stocks = AsyncMock(return_value=[])
        scraper.scrape_us_stocks = AsyncMock(return_value=[])
        scraper.scrape_cn_indices = AsyncMock(return_value=[])
        scraper.scrape_global_indices = AsyncMock(return_value=[])

        svc = AssetSearchService(asset_master_store=store, akshare_scraper=scraper)
        result = await svc.refresh_master(markets=[Market.CN])

        # 只 CN 出现在结果中（HK/US 没有 key）
        assert "cn_stocks" in result
        assert "hk_stocks" not in result
        assert "us_stocks" not in result
        # 指数和 funds_mirror 始终全量执行
        assert "cn_indices" in result
        assert "global_indices" in result
        assert "funds_mirror" in result
        # HK/US scraper 方法没被调用
        scraper.scrape_hk_stocks.assert_not_called()
        scraper.scrape_us_stocks.assert_not_called()

    async def test_refresh_master_missing_scraper_method(self):
        """scraper 缺方法（S2 未交付场景）→ 该项返回 -1，不阻塞其他。"""
        store = _mock_store()
        store.upsert_batch.return_value = 0

        scraper = MagicMock()
        # 故意删掉所有 scrape_* 方法 → getattr 返回 MagicMock 默认值（非 callable 的 None 替代）
        # 这里用更精确的：把属性删掉，让 getattr 返回 None
        del scraper.scrape_cn_stocks
        del scraper.scrape_hk_stocks
        del scraper.scrape_us_stocks
        del scraper.scrape_cn_indices
        del scraper.scrape_global_indices
        # MagicMock 删属性后 getattr 返回新的 MagicMock（仍 callable）→ 改用 spec
        # 重新构建：用不含这些方法的 spec
        scraper = MagicMock(spec=[])  # spec=[] → 任何属性访问都会触发 AttributeError

        svc = AssetSearchService(asset_master_store=store, akshare_scraper=scraper)
        result = await svc.refresh_master()

        # 所有 scraper-driven 目标都 -1（方法不存在）
        assert result["cn_stocks"] == -1
        assert result["hk_stocks"] == -1
        assert result["us_stocks"] == -1
        assert result["cn_indices"] == -1
        assert result["global_indices"] == -1
        # funds_mirror 不依赖 scraper，仍正常（store mock 默认 0）
        assert result["funds_mirror"] == 0


# ---------------------------------------------------------------------------
# sync_fund_mirror()
# ---------------------------------------------------------------------------


class TestSyncFundMirror:
    async def test_sync_fund_mirror_delegates(self):
        """sync_fund_mirror 完全委托 store.mirror_funds()，返回其结果。"""
        store = _mock_store()
        store.mirror_funds.return_value = 42

        svc = AssetSearchService(asset_master_store=store, akshare_scraper=_mock_scraper())
        result = await svc.sync_fund_mirror()

        store.mirror_funds.assert_called_once_with()
        assert result == 42

    async def test_sync_fund_mirror_propagates_zero(self):
        """store.mirror_funds 返回 0（DB 未启用）→ 不被 service 改写。"""
        store = _mock_store()
        store.mirror_funds.return_value = 0

        svc = AssetSearchService(asset_master_store=store, akshare_scraper=_mock_scraper())
        result = await svc.sync_fund_mirror()
        assert result == 0
