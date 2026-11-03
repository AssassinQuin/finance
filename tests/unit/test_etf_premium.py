from datetime import date

import pytest

from fcli.core.models.asset import Asset, AssetType, Market
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.services.etf_premium_service import ETFPremiumService
from fcli.services.scrapers.etf_premium_scraper import ETFPremiumScraper
from fcli.services.scrapers.fund_nav_quote_source import NavPoint


class FakeHttpClient:
    async def fetch(self, url: str, **kwargs: object) -> object:
        if "kline/get" in url:
            return {
                "rc": 0,
                "data": {
                    "name": "标普500ETF国泰",
                    "klines": ["2026-10-22,2.100", "2026-10-23,2.050", "2026-10-26,2.200"],
                },
            }
        raise AssertionError(f"unexpected url: {url}")


class FakeFundNavSource:
    async def fetch_nav_history(self, asset, start_date: date | None = None) -> list[NavPoint]:
        assert asset.code == "159612"
        return [
            NavPoint(nav=2.0, date=date(2026, 10, 22)),
            NavPoint(nav=2.0, date=date(2026, 10, 23)),
            NavPoint(nav=2.0, date=date(2026, 10, 26)),
        ]


async def test_etf_premium_scraper_aligns_price_and_nav_by_trade_date():
    scraper = ETFPremiumScraper(http_client=FakeHttpClient(), fund_nav_source=FakeFundNavSource())

    records = await scraper.fetch_history(
        code="159612",
        start_date=date(2026, 10, 22),
        asset=Asset(code="159612", api_code="159612", name="标普500ETF", type=AssetType.FUND, market=Market.CN),
    )

    assert records == [
        ETFPremiumHistory(
            etf_code="159612",
            etf_name="标普500ETF国泰",
            trade_date=date(2026, 10, 22),
            close_price=2.1,
            nav=2.0,
            premium_rate=5.0,
        ),
        ETFPremiumHistory(
            etf_code="159612",
            etf_name="标普500ETF国泰",
            trade_date=date(2026, 10, 23),
            close_price=2.05,
            nav=2.0,
            premium_rate=2.5,
        ),
        ETFPremiumHistory(
            etf_code="159612",
            etf_name="标普500ETF国泰",
            trade_date=date(2026, 10, 26),
            close_price=2.2,
            nav=2.0,
            premium_rate=10.0,
        ),
    ]


class FakePremiumStore:
    def __init__(self) -> None:
        self.records: list[ETFPremiumHistory] = []
        self.schema_ensured = False

    async def ensure_schema(self) -> None:
        self.schema_ensured = True

    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        self.records = records
        return True


class FakePremiumScraper:
    def __init__(self) -> None:
        self.called = False

    async def fetch_history(
        self,
        code: str,
        start_date: date | None,
        asset=None,
    ) -> list[ETFPremiumHistory]:
        self.called = True
        return [
            ETFPremiumHistory(
                etf_code=code,
                etf_name="测试ETF",
                trade_date=date(2026, 10, 23),
                close_price=2.05,
                nav=2.0,
                premium_rate=2.5,
            )
        ]


async def test_etf_premium_service_saves_fetched_history(monkeypatch):
    store = FakePremiumStore()
    scraper = FakePremiumScraper()
    service = ETFPremiumService(store=store, scraper=scraper, default_codes=["159612", "159659"])
    monkeypatch.setattr(service, "_build_asset", lambda code: object())

    result = await service.update_history(start_date=date(2026, 10, 23))

    assert scraper.called
    # v6 SQLite：schema 由 db.init 自动建，service 不再调 ensure_schema
    assert [r.etf_code for r in store.records] == ["159612", "159659"]
    assert result == store.records


class EmptyPremiumScraper:
    async def fetch_history(
        self,
        code: str,
        start_date: date | None,
        asset=None,
    ) -> list[ETFPremiumHistory]:
        return []


async def test_etf_premium_service_handles_empty_history():
    service = ETFPremiumService(store=FakePremiumStore(), scraper=EmptyPremiumScraper())

    result = await service.update_history(start_date=date(2026, 10, 23))

    assert result == []


class PartialSaveStore(FakePremiumStore):
    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        await super().save_history(records)
        return False


async def test_etf_premium_service_exposes_whether_history_was_saved():
    failed_service = ETFPremiumService(store=PartialSaveStore(), scraper=FakePremiumScraper())
    await failed_service.update_history(start_date=date(2026, 10, 23))
    assert failed_service.last_save_succeeded is False

    successful_service = ETFPremiumService(store=FakePremiumStore(), scraper=FakePremiumScraper())
    await successful_service.update_history(start_date=date(2026, 10, 23))
    assert successful_service.last_save_succeeded is True


async def test_etf_premium_requests_are_sequential_to_avoid_source_rate_limits():
    import asyncio

    from fcli.services.scrapers.etf_premium_scraper import gather_premium_history

    class SequentialProbeScraper:
        def __init__(self) -> None:
            self.active = False

        async def fetch_history(self, code: str, start_date: date | None) -> list[ETFPremiumHistory]:
            assert not self.active, "requests overlapped"
            self.active = True
            await asyncio.sleep(0)
            self.active = False
            return []

    records = await gather_premium_history(SequentialProbeScraper(), ["159659", "159612"], None)

    assert records == []


class FakeStatsStore:
    """get_percentile_stats 数据源：可控的日期×溢价率序列。"""

    def __init__(self, records: list[ETFPremiumHistory]) -> None:
        self.records = records

    async def get_history(self, codes=None, limit: int = 500) -> list[ETFPremiumHistory]:
        return [r for r in self.records if codes is None or r.etf_code in codes]


def _rows(code: str, rates_dates: list[tuple[str, float]]) -> list[ETFPremiumHistory]:
    return [
        ETFPremiumHistory(
            etf_code=code,
            etf_name=f"ETF{code}",
            trade_date=date.fromisoformat(d),
            close_price=2.0,
            nav=2.0,
            premium_rate=r,
        )
        for d, r in rates_dates
    ]


class TestPercentileRank:
    def test_percentile_rank_basic(self):
        from fcli.services.etf_premium_service import percentile_rank

        # CDF 语义（含自身）：5.0 是 [1,2,5,3] 最大值 → 100%
        assert percentile_rank(5.0, [1.0, 2.0, 5.0, 3.0]) == 100.0
        assert percentile_rank(3.0, [1.0, 2.0, 3.0, 5.0]) == 75.0  # ≤3 的有 3 个
        assert percentile_rank(1.0, [1.0, 2.0]) == 50.0
        assert percentile_rank(9.9, [1.0, 2.0]) == 100.0

    def test_percentile_rank_empty_returns_none(self):
        from fcli.services.etf_premium_service import percentile_rank

        assert percentile_rank(1.0, []) is None


class TestGetPercentileStats:
    def _make_svc(self, records):
        from fcli.services.etf_premium_service import ETFPremiumService

        svc = ETFPremiumService.__new__(ETFPremiumService)
        svc._store = FakeStatsStore(records)
        svc._scraper = None
        svc._default_codes = []
        return svc

    async def test_stats_windows_and_latest(self):
        """当日=最新行；YTD/3年/历史三窗口百分位与样本数。"""
        rows = _rows(
            "159612",
            [
                ("2023-11-15", 1.0),  # 3 年内、非 YTD
                ("2024-06-03", 2.0),  # 3 年内
                ("2025-12-31", 3.0),  # 3 年内（恰好在 3y 边界附近）
                ("2026-03-10", 4.0),  # YTD
                ("2026-10-30", 5.0),  # 当日（最新）
            ],
        )
        svc = self._make_svc(rows)
        stats = await svc.get_percentile_stats(["159612"])

        assert stats["159612"]["latest_rate"] == 5.0
        assert stats["159612"]["latest_date"] == date(2026, 10, 30)
        # YTD 窗口只有 4.0 与 5.0 → 5.0 高于 2/2 → 100%
        assert stats["159612"]["ytd"]["percentile"] == 100.0
        assert stats["159612"]["ytd"]["n"] == 2
        # 3 年窗口含 2023-11-15 起 5 条 → 100%
        assert stats["159612"]["three_year"]["n"] == 5
        assert stats["159612"]["all"]["n"] == 5

    async def test_latest_not_always_max(self):
        rows = _rows(
            "159659",
            [
                ("2026-01-05", 8.0),
                ("2026-10-29", 4.0),
                ("2026-10-30", 6.0),  # 当日
            ],
        )
        svc = self._make_svc(rows)
        stats = await svc.get_percentile_stats(["159659"])
        assert stats["159659"]["latest_rate"] == 6.0
        # CDF：≤6.0 的有 {4.0, 6.0} = 2/3
        assert stats["159659"]["ytd"]["percentile"] == pytest.approx(66.67, abs=0.1)
        assert stats["159659"]["ytd"]["n"] == 3
