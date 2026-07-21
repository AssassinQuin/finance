"""FundNavQuoteSource 基金净值数据源测试。"""

from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market
from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource

# 构造 pingzhongdata 风格的 JS 响应(最新一条在数组末尾)
PINGZHONGDATA_OK = (
    'var fS_name = "广发中债7-10年国开债指数A";\n'
    'var fS_code = "003376";\n'
    'var Data_netWorthTrend = ['
    '{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""},'
    '{"x":1784476800000,"y":1.3769,"equityReturn":-0.01,"unitMoney":""}'
    '];\n'
    'var Data_ACWorthTrend = [];'
)

HTML_ERROR = '<!doctype html><html><head><title>页面未找到</title></head></html>'


def _make_source(fetch_return) -> tuple[FundNavQuoteSource, MagicMock]:
    settings = MagicMock()
    settings.datasource.fund.nav_api_url = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
    http_client = MagicMock()
    http_client.fetch = AsyncMock(return_value=fetch_return)
    return FundNavQuoteSource(http_client=http_client, config=settings), http_client


def _fund_asset(code: str = "003376") -> Asset:
    return Asset(code=code, api_code=code, name="测试基金", market=Market.CN, type=AssetType.FUND)


class TestFundNavQuoteSource:
    async def test_parses_latest_nav(self):
        src, _ = _make_source(PINGZHONGDATA_OK)
        q = await src.fetch_single(_fund_asset())
        assert q is not None
        assert q.price == 1.3769                  # 数组末尾最新净值
        assert q.change_percent == -0.01          # equityReturn
        assert q.name == "广发中债7-10年国开债指数A"
        assert q.extra["data_type"] == "daily_nav"
        assert q.update_time.year == 2026          # 取净值日期戳(ms)

    async def test_html_error_page_returns_none(self):
        src, _ = _make_source(HTML_ERROR)
        assert await src.fetch_single(_fund_asset()) is None

    async def test_missing_net_worth_trend_returns_none(self):
        src, _ = _make_source('var fS_name = "x"; var other = 1;')
        assert await src.fetch_single(_fund_asset()) is None

    async def test_fetch_none_returns_none(self):
        src, _ = _make_source(None)
        assert await src.fetch_single(_fund_asset()) is None

    async def test_name(self):
        src, _ = _make_source(None)
        assert src.name == "fund_nav"


class TestFundNavFetchAllErrorLogging:
    async def test_exception_logged_not_swallowed(self, caplog):
        """R12: fetch_all 中单个 asset 异常必须记录 warning, 不能静默丢弃。"""
        import logging

        settings = MagicMock()
        settings.datasource.fund.nav_api_url = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
        http_client = MagicMock()
        http_client.fetch = AsyncMock(side_effect=[PINGZHONGDATA_OK, RuntimeError("net error")])
        src = FundNavQuoteSource(http_client=http_client, config=settings)

        with caplog.at_level(logging.WARNING):
            quotes = await src.fetch_all([_fund_asset("003376"), _fund_asset("161725")])

        # 成功的保留, 失败的不在结果里
        assert [q.code for q in quotes] == ["003376"]
        # 失败必须被记录(R12), 不能静默吞
        assert any("161725" in r.getMessage() for r in caplog.records)
