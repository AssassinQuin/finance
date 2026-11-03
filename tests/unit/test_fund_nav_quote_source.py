"""FundNavQuoteSource 基金净值数据源测试。"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

from fcli.models import Asset, AssetType, Market
from fcli.sources.fund_nav import FundNavQuoteSource, NavPoint

PINGZHONGDATA_OK = 'var fS_name = "广发中债7-10年国开债指数A";\nvar fS_code = "003376";\nvar Data_netWorthTrend = [{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""},{"x":1784476800000,"y":1.3769,"equityReturn":-0.01,"unitMoney":""}];\nvar Data_ACWorthTrend = [];'
HTML_ERROR = "<!doctype html><html><head><title>页面未找到</title></head></html>"


def _make_source(fetch_return) -> tuple[FundNavQuoteSource, MagicMock]:
    settings = MagicMock()
    settings.datasource.fund.nav_api_url = "https://fund.eastmoney.com/pingzhongdata/{code}.js"
    http_client = MagicMock()
    http_client.fetch = AsyncMock(return_value=fetch_return)
    return (FundNavQuoteSource(http_client=http_client), http_client)


def _fund_asset(code: str = "003376") -> Asset:
    return Asset(code=code, api_code=code, name="测试基金", market=Market.CN, type=AssetType.FUND)


class TestFundNavQuoteSource:
    async def test_parses_latest_nav(self):
        src, _ = _make_source(PINGZHONGDATA_OK)
        q = await src.fetch_single(_fund_asset())
        assert q is not None
        assert q.price == 1.3769
        assert q.change_percent == -0.01
        assert q.name == "广发中债7-10年国开债指数A"
        assert q.extra["data_type"] == "daily_nav"
        assert q.update_time.year == 2026

    async def test_html_error_page_returns_none(self):
        src, _ = _make_source(HTML_ERROR)
        assert await src.fetch_single(_fund_asset()) is None


class TestFetchBaseNav:
    async def test_falls_back_to_prev_when_latest_is_today(self):
        """末条为「今日(CN)」时, 退到倒数第二条, 防止今日涨跌被重复计算。"""
        from zoneinfo import ZoneInfo

        from fcli.times import now_for_market

        cn_today_ms = int(now_for_market(Market.CN).replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000)
        text = f'var fS_name = "测试";\nvar Data_netWorthTrend = [{{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""}},{{"x":{cn_today_ms},"y":1.3800,"equityReturn":0.21,"unitMoney":""}}];\nvar Data_ACWorthTrend = [];'
        src, _ = _make_source(text)
        base = await src.fetch_base_nav(_fund_asset())
        assert base is not None
        assert base.nav == 1.377


class TestFetchNavHistory:
    async def test_returns_full_history_with_cn_dates(self):
        """返回完整净值历史，日期按中国市场时区解析。"""
        src, _ = _make_source(PINGZHONGDATA_OK)
        history = await src.fetch_nav_history(_fund_asset(), start_date=date(2026, 7, 1))
        assert history == [NavPoint(nav=1.377, date=date(2026, 7, 18)), NavPoint(nav=1.3769, date=date(2026, 7, 20))]
