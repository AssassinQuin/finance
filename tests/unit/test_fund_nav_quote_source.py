"""FundNavQuoteSource 基金净值数据源测试。"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market
from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource, NavPoint

# 构造 pingzhongdata 风格的 JS 响应(最新一条在数组末尾)
PINGZHONGDATA_OK = (
    'var fS_name = "广发中债7-10年国开债指数A";\n'
    'var fS_code = "003376";\n'
    "var Data_netWorthTrend = ["
    '{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""},'
    '{"x":1784476800000,"y":1.3769,"equityReturn":-0.01,"unitMoney":""}'
    "];\n"
    "var Data_ACWorthTrend = [];"
)

HTML_ERROR = "<!doctype html><html><head><title>页面未找到</title></head></html>"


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
        assert q.price == 1.3769  # 数组末尾最新净值
        assert q.change_percent == -0.01  # equityReturn
        assert q.name == "广发中债7-10年国开债指数A"
        assert q.extra["data_type"] == "daily_nav"
        assert q.update_time.year == 2026  # 取净值日期戳(ms)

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


class TestFetchBaseNav:
    async def test_returns_latest_nav_and_date(self):
        """末条净值非今日(CN)时, 返回末条 nav + CN 解析日期。"""
        src, _ = _make_source(PINGZHONGDATA_OK)
        base = await src.fetch_base_nav(_fund_asset())
        assert base is not None
        assert isinstance(base, NavPoint)
        assert base.nav == 1.3769  # trend 末条 y
        # 末条 x=1784476800000 → CN 日期 2026-07-20(实际 CN 解析)
        assert base.date == date(2026, 7, 20)

    async def test_falls_back_to_prev_when_latest_is_today(self):
        """末条为「今日(CN)」时, 退到倒数第二条, 防止今日涨跌被重复计算。"""
        from zoneinfo import ZoneInfo

        from fcli.utils.time_util import now_for_market

        cn_today_ms = int(now_for_market(Market.CN).replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)
        text = (
            'var fS_name = "测试";\n'
            "var Data_netWorthTrend = ["
            '{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""},'
            f'{{"x":{cn_today_ms},"y":1.3800,"equityReturn":0.21,"unitMoney":""}}'
            "];\n"
            "var Data_ACWorthTrend = [];"
        )
        src, _ = _make_source(text)
        base = await src.fetch_base_nav(_fund_asset())
        assert base is not None
        assert base.nav == 1.3770  # 退到倒数第二条, 不用今日的 1.3800

    async def test_html_error_returns_none(self):
        """HTML 错误页(无 Data_netWorthTrend) 返回 None。"""
        src, _ = _make_source(HTML_ERROR)
        assert await src.fetch_base_nav(_fund_asset()) is None


class TestFetchNavHistory:
    async def test_returns_full_history_with_cn_dates(self):
        """返回完整净值历史，日期按中国市场时区解析。"""
        src, _ = _make_source(PINGZHONGDATA_OK)

        history = await src.fetch_nav_history(_fund_asset(), start_date=date(2026, 7, 1))

        assert history == [
            NavPoint(nav=1.3770, date=date(2026, 7, 18)),
            NavPoint(nav=1.3769, date=date(2026, 7, 20)),
        ]


class TestDataKindEmission:
    async def test_fetch_single_emits_daily_nav_data_kind(
        self,
    ):
        """fund_nav 产出的 Quote 必须带 data_kind=DAILY_NAV（状态列/TTL 依据）。"""
        from unittest.mock import AsyncMock, MagicMock

        from fcli.core.models import AssetType, DataKind, Market
        from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource

        src = FundNavQuoteSource.__new__(FundNavQuoteSource)
        src._http_client = MagicMock()
        trend = (
            'var fS_name = "广发中债7-10年国开债指数A"; '
            'var Data_netWorthTrend = [{"x":1793203200000,"y":1.4023,"equityReturn":0.12}];'
        )
        src._http_client.fetch = AsyncMock(return_value=trend)
        src._config = MagicMock()
        src._config.datasource.fund.nav_api_url = "https://fund.eastmoney.com/pingzhongdata/{code}.js"

        asset = Asset(code="003376", api_code="of003376", name="广发中债", market=Market.CN, type=AssetType.FUND)
        q = await src.fetch_single(asset)
        assert q is not None
        assert q.data_kind is DataKind.DAILY_NAV
