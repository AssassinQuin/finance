"""Unit tests for WatchlistService fund probe."""

from datetime import datetime
from unittest.mock import AsyncMock

from fcli.core.models import Asset, AssetType, Market, Quote
from fcli.services.watchlist_service import WatchlistService


def _probe_returning(quote: Quote | None) -> AsyncMock:
    probe = AsyncMock()
    probe.fetch_single = AsyncMock(return_value=quote)
    return probe


def _probe_raising(exc: Exception) -> AsyncMock:
    probe = AsyncMock()
    probe.fetch_single = AsyncMock(side_effect=exc)
    return probe


class TestResolveType:
    async def test_no_probe_returns_original(self):
        service = WatchlistService(fund_probe=None)
        asset = Asset(
            code="000218", api_code="sz000218", name="000218", market=Market.CN, type=AssetType.STOCK
        )

        result = await service._resolve_type(asset)

        assert result is asset

    async def test_fund_no_probe_returns_original(self):
        service = WatchlistService(fund_probe=None)
        asset = Asset(
            code="159612", api_code="sz159612", name="159612", market=Market.CN, type=AssetType.FUND
        )

        result = await service._resolve_type(asset)

        assert result is asset

    async def test_fund_with_code_name_probes_for_name(self):
        quote = Quote(
            code="159612",
            name="标普500ETF国泰",
            price=1.9030,
            change_percent=0.27,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
        )
        probe = _probe_returning(quote)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="159612", api_code="sz159612", name="159612", market=Market.CN, type=AssetType.FUND
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.FUND
        assert result.name == "标普500ETF国泰"
        probe.fetch_single.assert_awaited_once()

    async def test_fund_with_real_name_skips_probe(self):
        probe = _probe_returning(None)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="159612",
            api_code="sz159612",
            name="标普500ETF国泰",
            market=Market.CN,
            type=AssetType.FUND,
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.FUND
        assert result.name == "标普500ETF国泰"
        probe.fetch_single.assert_not_called()

    async def test_fund_probe_none_keeps_code_name(self):
        probe = _probe_returning(None)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="159001", api_code="sz159001", name="159001", market=Market.CN, type=AssetType.FUND
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.FUND
        assert result.name == "159001"

    async def test_non_ambiguous_stock_skips_probe(self):
        probe = _probe_returning(None)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="600519", api_code="sh600519", name="600519", market=Market.CN, type=AssetType.STOCK
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.STOCK
        probe.fetch_single.assert_not_called()

    async def test_ambiguous_code_probe_hit_flips_to_fund(self):
        quote = Quote(
            code="000218",
            name="国泰黄金联接A",
            price=3.38,
            change_percent=-0.34,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
        )
        probe = _probe_returning(quote)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="000218", api_code="sz000218", name="000218", market=Market.CN, type=AssetType.STOCK
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.FUND
        assert result.name == "国泰黄金联接A"
        probe.fetch_single.assert_awaited_once()

    async def test_ambiguous_code_probe_none_keeps_stock(self):
        probe = _probe_returning(None)
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="000001", api_code="sz000001", name="000001", market=Market.CN, type=AssetType.STOCK
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.STOCK
        assert result.name == "000001"

    async def test_ambiguous_code_probe_exception_keeps_stock(self):
        probe = _probe_raising(RuntimeError("network down"))
        service = WatchlistService(fund_probe=probe)
        asset = Asset(
            code="000218", api_code="sz000218", name="000218", market=Market.CN, type=AssetType.STOCK
        )

        result = await service._resolve_type(asset)

        assert result.type is AssetType.STOCK


class TestAddAssets:
    async def test_ambiguous_fund_is_probed_and_added(self, tmp_path, monkeypatch):
        from fcli.core import storage as storage_module

        monkeypatch.setattr(storage_module.FileStorage, "__init__", lambda self: _init_storage(self, tmp_path))

        quote = Quote(
            code="000218",
            name="国泰黄金联接A",
            price=3.38,
            change_percent=-0.34,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
        )
        probe = _probe_returning(quote)
        service = WatchlistService(fund_probe=probe)

        added = await service.add_assets(["000218"])

        assert added == 1
        assets = await service.list_assets()
        assert len(assets) == 1
        assert assets[0].type is AssetType.FUND
        assert assets[0].name == "国泰黄金联接A"

    async def test_non_ambiguous_stock_not_probed(self, tmp_path, monkeypatch):
        from fcli.core import storage as storage_module

        monkeypatch.setattr(storage_module.FileStorage, "__init__", lambda self: _init_storage(self, tmp_path))

        probe = _probe_returning(None)
        service = WatchlistService(fund_probe=probe)

        added = await service.add_assets(["600519"])

        assert added == 1
        probe.fetch_single.assert_not_called()


def _init_storage(file_storage, tmp_path):
    file_storage.storage_dir = tmp_path
    file_storage.storage_file = tmp_path / "watchlist.json"
