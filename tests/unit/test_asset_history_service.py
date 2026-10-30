"""AssetHistoryService 测试：快照映射规则 + 回填路由."""

from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, DataKind, Market, Quote
from fcli.services.asset_history_service import AssetHistoryService


def _asset(code, type_=AssetType.FUND) -> Asset:
    return Asset(code=code, api_code=code, name=code, market=Market.CN, type=type_, extra={})


def _quote(code, price, kind=DataKind.REALTIME) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        change_percent=0.0,
        update_time=datetime(2026, 10, 31, 10, 0),
        market=Market.CN,
        type=AssetType.FUND,
        data_kind=kind,
        extra={},
    )


def _make_service(nav_history=None, kline=None):
    svc = AssetHistoryService.__new__(AssetHistoryService)
    svc._store = MagicMock()
    svc._store.upsert_batch = AsyncMock(side_effect=lambda pts: len(pts))
    svc._fund_nav_source = MagicMock()
    svc._fund_nav_source.fetch_nav_history = AsyncMock(return_value=nav_history or [])
    svc._kline_scraper = MagicMock()
    svc._kline_scraper.fetch_daily_close = AsyncMock(return_value=("名称", kline or {}))
    return svc


class TestRecordFromQuotes:
    async def test_otc_estimate_not_stored(self):
        """场外盘中估值不入库（估值≠净值，分析序列只收净值/收盘）。"""
        svc = _make_service()
        n = await svc.record_from_quotes([_quote("007605", 1.61, DataKind.ESTIMATE)])
        assert n == 0
        svc._store.upsert_batch.assert_not_awaited()

    async def test_otc_daily_nav_stored_as_nav(self):
        svc = _make_service()
        n = await svc.record_from_quotes([_quote("007605", 1.40, DataKind.DAILY_NAV)])
        assert n == 1
        points = svc._store.upsert_batch.call_args.args[0]
        assert points[0].data_kind == "nav"
        assert points[0].source == "quote"
        assert points[0].trade_date == date.today()

    async def test_listed_realtime_stored_as_close_snapshot(self):
        svc = _make_service()
        n = await svc.record_from_quotes([_quote("159612", 2.05, DataKind.REALTIME)])
        assert n == 1
        points = svc._store.upsert_batch.call_args.args[0]
        assert points[0].data_kind == "close"
        assert points[0].source == "quote"

    async def test_invalid_price_skipped(self):
        svc = _make_service()
        assert await svc.record_from_quotes([_quote("159612", 0.0)]) == 0


class TestBackfill:
    async def test_otc_fund_uses_nav_history(self):
        from fcli.services.scrapers.fund_nav_quote_source import NavPoint

        nav = [NavPoint(nav=1.0, date=date(2026, 1, 5)), NavPoint(nav=1.1, date=date(2026, 1, 6))]
        svc = _make_service(nav_history=nav)
        result = await svc.backfill([_asset("007605")], since=None)
        assert result["007605"] == 2
        points = svc._store.upsert_batch.call_args.args[0]
        assert all(p.data_kind == "nav" for p in points)
        assert all(p.source == "pingzhongdata" for p in points)

    async def test_listed_and_index_use_kline(self):
        kline = {date(2026, 1, 5): 2.0, date(2026, 1, 6): 2.1}
        svc = _make_service(kline=kline)
        assets = [_asset("159612"), _asset("510300", type_=AssetType.INDEX)]
        result = await svc.backfill(assets, since=None)
        assert result["159612"] == 2
        assert result["510300"] == 2
        points = svc._store.upsert_batch.call_args.args[0]
        assert all(p.data_kind == "close" for p in points)

    async def test_backfill_failure_isolated_per_asset(self):
        """单只失败不阻塞其他（R12 留痕）。"""
        from datetime import date as d

        kline = {d(2026, 1, 5): 2.0}
        svc = _make_service(kline=kline)
        svc._fund_nav_source.fetch_nav_history = AsyncMock(side_effect=RuntimeError("net"))
        result = await svc.backfill([_asset("007605"), _asset("159612")], since=None)
        assert result["007605"] == -1  # 失败显性化
        assert result["159612"] == 1
