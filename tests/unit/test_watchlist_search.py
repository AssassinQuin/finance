"""Unit tests for WatchlistService search-driven add (Slice 4).

Covers:
- ``add_by_search`` (single / multiple / zero results)
- ``add_assets`` 修复 R12 silent-success bug：
  - 已知 code（探针命中）→ 直接 add，不触发 search
  - 未知 code（探针未解析 + search 注入）→ 触发 search 兜底
  - 未知 code + search 也找不到 → 抛 ``AssetNotFoundError``
"""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from fcli.core.exceptions import AssetNotFoundError
from fcli.core.models import AssetMaster, AssetType, Market
from fcli.services.watchlist_service import WatchlistService


def _master(
    code: str = "600519",
    name: str = "贵州茅台",
    asset_type: AssetType = AssetType.STOCK,
    market: Market = Market.CN,
) -> AssetMaster:
    return AssetMaster(
        code=code,
        name=name,
        asset_type=asset_type,
        market=market,
        source="test",
    )


def _make_search_service(results: list[AssetMaster]) -> AsyncMock:
    """构造假的 AssetSearchService，``search`` 固定返回 results。"""
    svc = AsyncMock()
    svc.search = AsyncMock(return_value=results)
    return svc


def _make_storage(return_add: bool = True) -> AsyncMock:
    """构造假的 FileStorage，``add`` 返回 return_add。"""
    storage = AsyncMock()
    storage.add = AsyncMock(return_value=return_add)
    return storage


# ===========================================================================
# add_by_search
# ===========================================================================


class TestAddByName:
    async def test_add_by_name_single_result_auto_add(self):
        """search 返回 1 条 → 自动 add + 不触发交互。"""
        storage = _make_storage(return_add=True)
        search = _make_search_service([_master("600519", "贵州茅台")])
        service = WatchlistService(storage=storage, asset_search_service=search)

        result = await service.add_by_search("茅台", interactive=True)

        assert result == ["600519"]
        search.search.assert_awaited_once_with("茅台")
        storage.add.assert_awaited_once()
        # 检查加入的 Asset.code 大写化 + name 来自 master
        added_asset = storage.add.call_args[0][0]
        assert added_asset.code == "600519"
        assert added_asset.name == "贵州茅台"

    async def test_add_by_name_multiple_results_interactive_picks_first(self):
        """search 返回 3 条 + interactive=False → 自动选第 1 个。"""
        candidates = [
            _master("600519", "贵州茅台"),
            _master("000858", "五粮液"),
            _master("600809", "山西汾酒"),
        ]
        storage = _make_storage(return_add=True)
        search = _make_search_service(candidates)
        service = WatchlistService(storage=storage, asset_search_service=search)

        result = await service.add_by_search("白酒", interactive=False)

        assert result == ["600519"]
        # 只 add 第一个，不会 add 多次
        storage.add.assert_awaited_once()
        added_asset = storage.add.call_args[0][0]
        assert added_asset.code == "600519"
        assert added_asset.name == "贵州茅台"

    async def test_add_by_name_zero_results_raises(self):
        """search 返回 0 条 → 抛 AssetNotFoundError（不静默成功）。"""
        storage = _make_storage(return_add=True)
        search = _make_search_service([])
        service = WatchlistService(storage=storage, asset_search_service=search)

        with pytest.raises(AssetNotFoundError) as exc_info:
            await service.add_by_search("不存在的资产XYZ")

        assert "不存在的资产XYZ" in str(exc_info.value)
        storage.add.assert_not_called()  # R12: 0 结果时不应该 add 任何东西

    async def test_add_by_name_idempotent_returns_empty(self):
        """搜索命中但 code 已在 watchlist → 返回空 list（idempotent）。"""
        storage = _make_storage(return_add=False)  # add 返回 False = 已存在
        search = _make_search_service([_master("600519", "贵州茅台")])
        service = WatchlistService(storage=storage, asset_search_service=search)

        result = await service.add_by_search("茅台")

        assert result == []
        storage.add.assert_awaited_once()  # 尝试 add 但没成功

    async def test_add_by_name_no_search_service_raises(self):
        """未注入 asset_search_service → 显式抛 AssetNotFoundError。"""
        storage = _make_storage()
        service = WatchlistService(storage=storage, asset_search_service=None)

        with pytest.raises(AssetNotFoundError):
            await service.add_by_search("茅台")


# ===========================================================================
# add_assets R12 修复（unknown code 走 search 兜底 / 失败抛错）
# ===========================================================================


class TestAddAssetsSearchFallback:
    async def test_add_by_code_known_in_db_no_search(self):
        """已在 DB / 探针命中的 code → 直接 add，不触发 search。

        模拟：fund_probe 返回有效 quote → _resolve_type 把 name 改为 quote.name，
        所以 _enrich_or_fail 的 ``asset.name == asset.code`` 判断为 False，不触发 search。
        """
        from fcli.core.models import Asset, Quote

        # fund_probe 返回有效 quote，让 _resolve_type 把 name 从 "000001" 改为 "平安银行"
        probe = AsyncMock()
        quote = Quote(
            code="000001",
            name="平安银行",
            price=10.0,
            change_percent=0.5,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
        )
        probe.fetch_single = AsyncMock(return_value=quote)

        search = _make_search_service([_master("000001", "平安银行")])  # search 不应该被调用
        storage = _make_storage(return_add=True)
        service = WatchlistService(storage=storage, asset_search_service=search, fund_probe=probe)

        count = await service.add_assets(["000001"])

        assert count == 1
        search.search.assert_not_called()  # 关键断言：探针已命中，不触发 search
        # 加入的 Asset 用探针给的 name
        added_asset = storage.add.call_args[0][0]
        assert isinstance(added_asset, Asset)
        assert added_asset.name == "平安银行"

    async def test_add_by_code_unknown_triggers_search_fallback(self):
        """未在 DB 的 code → 触发 search → 找到则 add（无 fund_probe 时 name 仍为 code）。"""
        search_results = [_master("600519", "贵州茅台")]
        search = _make_search_service(search_results)
        storage = _make_storage(return_add=True)
        # 不注入 fund_probe → _resolve_type 直接返回原 asset，name 仍为 "600519"
        service = WatchlistService(storage=storage, asset_search_service=search, fund_probe=None)

        count = await service.add_assets(["600519"])

        assert count == 1
        search.search.assert_awaited_once_with("600519")
        # add 的 asset 被 search 结果覆盖了 name
        added_asset = storage.add.call_args[0][0]
        assert added_asset.name == "贵州茅台"
        assert added_asset.code == "600519"

    async def test_add_by_code_unknown_search_miss_raises(self):
        """未在 DB 的 code + search 也找不到 → 抛 AssetNotFoundError（R12 回归保护）。"""
        search = _make_search_service([])  # search miss
        storage = _make_storage(return_add=True)
        service = WatchlistService(storage=storage, asset_search_service=search, fund_probe=None)

        with pytest.raises(AssetNotFoundError) as exc_info:
            await service.add_assets(["999999"])

        assert "999999" in str(exc_info.value)
        storage.add.assert_not_called()  # R12: 找不到时绝不能 add

    async def test_add_by_code_unknown_no_search_keeps_legacy_silent(self):
        """未注入 search + 探针未命中 → 保留旧行为（不抛错，添加 name=code 的 asset）。

        向后兼容：搜索服务不可用时（offline / 未刷新 DB），用户 add 600519 仍然能加进去。
        """
        storage = _make_storage(return_add=True)
        service = WatchlistService(storage=storage, asset_search_service=None, fund_probe=None)

        count = await service.add_assets(["600519"])

        assert count == 1
        added_asset = storage.add.call_args[0][0]
        assert added_asset.code == "600519"
        assert added_asset.name == "600519"  # 旧行为：name 留空为 code

    async def test_add_multiple_codes_mixed(self):
        """批量 add：已知 code（探针命中）+ 未知 code（search 兜底）+ search miss。

        第三个 search miss 应该让整个 add_assets 抛错（R12），即使前两个已 add 成功。
        """
        # 探针对 000001 命中，对 999999 不会因为 fetch_single 不抛 None 而命中
        from fcli.core.models import Quote

        probe = AsyncMock()
        good_quote = Quote(
            code="000001",
            name="平安银行",
            price=10.0,
            change_percent=0.5,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
        )
        # 第 1 次（000001）命中，第 2 次（999999）返回 None
        probe.fetch_single = AsyncMock(side_effect=[good_quote, None])
        search = _make_search_service([])  # search miss
        storage = _make_storage(return_add=True)
        service = WatchlistService(storage=storage, asset_search_service=search, fund_probe=probe)

        with pytest.raises(AssetNotFoundError):
            await service.add_assets(["000001", "999999"])

        # 第一个被 add 了，第二个因 search miss 抛错
        assert storage.add.await_count == 1
