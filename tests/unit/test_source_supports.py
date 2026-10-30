"""各源 supports 能力矩阵测试。"""

from fcli.core.models import Asset, AssetType, DataKind, Market
from fcli.services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource
from fcli.services.scrapers.sina_quote_source import SinaQuoteSource


def _asset(code, market=Market.CN, type_=AssetType.STOCK) -> Asset:
    return Asset(code=code, api_code=code, name="x", market=market, type=type_)


async def test_stock_sources_accept_stocks_and_indices():
    for src in (
        EastmoneyQuoteSource.__new__(EastmoneyQuoteSource),
        SinaQuoteSource.__new__(SinaQuoteSource),
    ):
        assert await src.supports(_asset("600519")) is True
        assert await src.supports(_asset("000300", type_=AssetType.INDEX)) is True
        assert await src.supports(_asset("AAPL", market=Market.US)) is True
        assert await src.supports(_asset("XAU", market=Market.GLOBAL, type_=AssetType.INDEX)) is True


async def test_stock_sources_reject_otc_fund_but_accept_listed():
    for src in (
        EastmoneyQuoteSource.__new__(EastmoneyQuoteSource),
        SinaQuoteSource.__new__(SinaQuoteSource),
    ):
        assert await src.supports(_asset("510300", type_=AssetType.FUND)) is True  # 场内
        assert await src.supports(_asset("007605", type_=AssetType.FUND)) is False  # 场外（0 开头）


async def test_fund_nav_only_supports_fund():
    src = FundNavQuoteSource.__new__(FundNavQuoteSource)
    assert await src.supports(_asset("007605", type_=AssetType.FUND)) is True
    assert await src.supports(_asset("600519")) is False


def test_fund_nav_declares_daily_nav_kind():
    assert FundNavQuoteSource.data_kinds == {DataKind.DAILY_NAV}
