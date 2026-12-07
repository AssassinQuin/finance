"""AssetHistoryService 测试：快照映射规则 + 回填路由."""

from datetime import date, datetime
from unittest.mock import AsyncMock, MagicMock

from fcli.history import AssetHistoryService
from fcli.models import Asset, AssetType, DataKind, Market, Quote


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
    svc._store.insert_ignore_batch = AsyncMock(side_effect=lambda pts: len(pts))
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
        n = await svc.record_from_quotes([_quote("007605", 1.4, DataKind.DAILY_NAV)])
        assert n == 1
        points = svc._store.insert_ignore_batch.call_args.args[0]
        assert points[0].data_kind == "nav"
        assert points[0].source == "quote"
        assert points[0].trade_date == date.today()

    async def test_listed_realtime_stored_as_close_snapshot(self):
        svc = _make_service()
        n = await svc.record_from_quotes([_quote("159612", 2.05, DataKind.REALTIME)])
        assert n == 1
        points = svc._store.insert_ignore_batch.call_args.args[0]
        assert points[0].data_kind == "close"
        assert points[0].source == "quote"


class TestBackfill:
    async def test_backfill_failure_isolated_per_asset(self):
        """单只失败不阻塞其他（R12 留痕）。"""
        from datetime import date as d

        kline = {d(2026, 1, 5): 2.0}
        svc = _make_service(kline=kline)
        svc._fund_nav_source.fetch_nav_history = AsyncMock(side_effect=RuntimeError("net"))
        result = await svc.backfill([_asset("007605"), _asset("159612")], since=None)
        assert result["007605"] == -1
        assert result["159612"] == 1

    async def test_backfill_incremental_starts_each_asset_from_its_latest_authoritative_date(self):
        """增量：净值/K 线两条路径都从各自最新权威日（含）起补；库里没有的代码退回 since。"""
        svc = _make_service(kline={date(2026, 12, 5): 2.0})
        latest = date(2026, 12, 4)
        since = date(2021, 12, 7)
        svc._store.latest_authoritative_dates = AsyncMock(
            return_value={
                "007605": {"pingzhongdata": latest},
                "159612": {"kline": latest},
                # 被"K 线失败→净值回退"写过的场内 ETF：行里混了净值来源
                "159915": {"kline": date(2026, 11, 30), "pingzhongdata": latest},
            }
        )

        result = await svc.backfill(
            [_asset("007605"), _asset("159612"), _asset("159915"), _asset("003376")], since=since, incremental=True
        )

        assert result == {"007605": 0, "159612": 1, "159915": 1, "003376": 0}
        svc._store.latest_authoritative_dates.assert_awaited_once_with(["007605", "159612", "159915", "003376"])
        assert [c.kwargs["start_date"] for c in svc._fund_nav_source.fetch_nav_history.call_args_list] == [
            latest,
            since,
        ]
        # K 线起点：行里只有 K 线的代码增量；混了净值行的代码全量，让 K 线把净值写过的行盖回去
        assert [c.args[2] for c in svc._kline_scraper.fetch_daily_close.call_args_list] == [latest, since]

    async def test_backfill_incremental_nav_fallback_keeps_small_window(self):
        """K 线失败后的净值回退：有权威行就从最新那天起，增量模式下不会用净值盖掉整段收盘价。

        行里混了两种来源的代码，回退起点取各来源里最新的那天（窗口最小）。
        """
        svc = _make_service()
        latest = date(2026, 12, 4)
        since = date(2021, 12, 7)
        svc._store.latest_authoritative_dates = AsyncMock(
            return_value={
                "159612": {"kline": latest},
                "163806": {"pingzhongdata": latest},
                "159915": {"kline": date(2026, 11, 30), "pingzhongdata": latest},
                "159659": {"kline": latest, "pingzhongdata": date(2026, 11, 30)},
            }
        )
        svc._kline_scraper.fetch_daily_close = AsyncMock(side_effect=RuntimeError("no kline"))

        result = await svc.backfill(
            [_asset("159612"), _asset("163806"), _asset("159915"), _asset("159659")], since=since, incremental=True
        )

        assert result == {"159612": 0, "163806": 0, "159915": 0, "159659": 0}
        assert [c.args[2] for c in svc._kline_scraper.fetch_daily_close.call_args_list] == [
            latest,
            since,
            since,
            since,
        ]
        assert [c.kwargs["start_date"] for c in svc._fund_nav_source.fetch_nav_history.call_args_list] == [latest] * 4


class TestSnapshotSemantics:
    async def test_snapshot_does_not_overwrite_backfilled_close(self):
        """缺陷修复：盘中快照不得覆盖已回填的同日真实收盘价（INSERT OR IGNORE）。"""

        from fcli import db
        from fcli.history import AssetHistoryService, AssetPriceHistoryStore
        from fcli.models import AssetPricePoint

        async with db.session(":memory:"):
            from fcli.times import now_for_market

            store = AssetPriceHistoryStore()
            # 回填先落真实收盘价 2.235（与快照同日：record_from_quotes 按市场时区取当日）
            await store.upsert_batch(
                [
                    AssetPricePoint(
                        code="513100",
                        trade_date=now_for_market(Market.CN).date(),
                        price=2.235,
                        data_kind="close",
                        source="kline",
                    )
                ]
            )
            svc = AssetHistoryService(store=store, fund_nav_source=object(), kline_scraper=object())
            # 盘中快照价 2.218 后到——不得覆盖
            n = await svc.record_from_quotes([_quote("513100", 2.218)])
            assert n == 0  # 被 IGNORE，零写入
            rows = await store.get_history("513100")
            assert rows[0].price == 2.235

    async def test_snapshot_date_uses_market_timezone(self, monkeypatch):
        """缺陷修复：快照交易日按资产所属市场时区取（美股不落北京日期）。"""
        from datetime import date

        import fcli.history as h
        from fcli import db

        captured = {}

        class _FakeNow:
            def __call__(self, market):
                captured["market"] = market
                from datetime import datetime, timezone

                return datetime(2026, 11, 2, 16, 0, tzinfo=timezone.utc)

        monkeypatch.setattr(h, "now_for_market", _FakeNow())
        async with db.session(":memory:"):
            store = h.AssetPriceHistoryStore()
            svc = h.AssetHistoryService(store=store, fund_nav_source=object(), kline_scraper=object())
            await svc.record_from_quotes([_quote("513100", 2.2)])
            rows = await store.get_history("513100")
            assert rows[0].trade_date == date(2026, 11, 2)
