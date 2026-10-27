from datetime import date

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
    assert store.schema_ensured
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
