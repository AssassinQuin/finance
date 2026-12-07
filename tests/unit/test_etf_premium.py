from datetime import date

from fcli.kline import ETFPremiumScraper
from fcli.models import Asset, AssetType, ETFPremiumHistory, Market
from fcli.premium import ETFPremiumService
from fcli.sources.fund_nav import NavPoint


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
        self.latest: list[ETFPremiumHistory] = []
        self.schema_ensured = False

    async def ensure_schema(self) -> None:
        self.schema_ensured = True

    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        self.records = records
        return True

    async def get_latest(self, codes: list[str]) -> list[ETFPremiumHistory]:
        return self.latest


class FakePremiumScraper:
    def __init__(self) -> None:
        self.called = False
        self.starts: dict[str, date | None] = {}

    async def fetch_history(self, code: str, start_date: date | None, asset=None) -> list[ETFPremiumHistory]:
        self.called = True
        self.starts[code] = start_date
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
    assert [r.etf_code for r in store.records] == ["159612", "159659"]
    assert result == store.records


class EmptyPremiumScraper:
    async def fetch_history(self, code: str, start_date: date | None, asset=None) -> list[ETFPremiumHistory]:
        return []


class PartialSaveStore(FakePremiumStore):
    async def save_history(self, records: list[ETFPremiumHistory]) -> bool:
        await super().save_history(records)
        return False


async def test_etf_premium_requests_are_sequential_to_avoid_source_rate_limits():
    import asyncio

    from fcli.premium import gather_premium_history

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
        from fcli.premium import percentile_rank

        assert percentile_rank(5.0, [1.0, 2.0, 5.0, 3.0]) == 100.0
        assert percentile_rank(3.0, [1.0, 2.0, 3.0, 5.0]) == 75.0
        assert percentile_rank(1.0, [1.0, 2.0]) == 50.0
        assert percentile_rank(9.9, [1.0, 2.0]) == 100.0

    def test_percentile_rank_empty_returns_none(self):
        from fcli.premium import percentile_rank

        assert percentile_rank(1.0, []) is None


class TestGetPercentileStats:
    def _make_svc(self, records):
        from fcli.premium import ETFPremiumService

        svc = ETFPremiumService.__new__(ETFPremiumService)
        svc._store = FakeStatsStore(records)
        svc._scraper = None
        svc._default_codes = []
        return svc

    async def test_stats_windows_and_latest(self):
        """当日=最新行；YTD/3年/历史三窗口百分位与样本数。"""
        rows = _rows(
            "159612",
            [("2024-01-15", 1.0), ("2024-06-03", 2.0), ("2025-12-31", 3.0), ("2026-03-10", 4.0), ("2026-10-30", 5.0)],
        )
        svc = self._make_svc(rows)
        stats = await svc.get_percentile_stats(["159612"])
        assert stats["159612"]["latest_rate"] == 5.0
        assert stats["159612"]["latest_date"] == date(2026, 10, 30)
        assert stats["159612"]["ytd"]["percentile"] == 100.0
        assert stats["159612"]["ytd"]["n"] == 2
        assert stats["159612"]["three_year"]["n"] == 5
        assert stats["159612"]["all"]["n"] == 5


class TestDefaultCodes:
    async def test_default_codes_filters_watchlist_etfs(self, monkeypatch):
        """v6：premium 默认 codes = watchlist 中 type==FUND 且场内的代码。"""

        from fcli import premium as prem
        from fcli.models import Asset

        assets = [
            Asset(code="513100", api_code="513100", name="纳指ETF", market="CN", type="FUND"),
            Asset(code="003376", api_code="003376", name="场外债", market="CN", type="FUND"),  # OTC 不含
            Asset(code="600519", api_code="sh600519", name="茅台", market="CN", type="STOCK"),
        ]

        class _FakeWL:
            async def list_assets(self):
                return assets

        monkeypatch.setattr(prem, "watchlist_service", _FakeWL())
        assert await prem.default_codes() == ["513100"]

    async def test_default_codes_empty_watchlist(self, monkeypatch):
        from fcli import premium as prem

        class _FakeWL:
            async def list_assets(self):
                return []

        monkeypatch.setattr(prem, "watchlist_service", _FakeWL())
        assert await prem.default_codes() == []


async def test_update_history_incremental_starts_each_code_from_its_latest_record(monkeypatch):
    """增量：每只从溢价表里自己的最新记录那天（含）起拉；库里没有的代码退回 start_date；默认不增量。"""
    latest = date(2026, 12, 3)
    start = date(2021, 12, 7)
    store = FakePremiumStore()
    store.latest = [
        ETFPremiumHistory(
            etf_code="159612", etf_name="标普", trade_date=latest, close_price=2.0, nav=1.9, premium_rate=5.0
        )
    ]
    scraper = FakePremiumScraper()
    service = ETFPremiumService(store=store, scraper=scraper, default_codes=["159612", "159659"])
    monkeypatch.setattr(service, "_build_asset", lambda code: object())

    await service.update_history(start_date=start, incremental=True)
    assert scraper.starts == {"159612": latest, "159659": start}

    await service.update_history(start_date=start)
    assert scraper.starts == {"159612": start, "159659": start}
