"""QuoteService 基金路由分流测试 (A' 方案)。

fundgz 实时估值下架后: 场内 ETF/LOF 走股票行情源(实时),
场外基金走净值源(日净值); 场内代码股票源无数据时兜底净值源(处理 163806 等边界)。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.core.models import Asset, AssetType, Market, Quote
from fcli.services.quote_service import QuoteService


@pytest.fixture(autouse=True)
def _silence_quote_logger():
    """隔离 quote_service 内部 logger。

    _save_quote 的 logger.info 把 LogContext 作为 logging 位置参数, 触发 % 格式化错误;
    在 session-scoped loop + 多测试下会被 logging handler 抛出并污染后续测试。
    mock 掉 logger 使测试稳定(该 logger 调用方式是既有问题, 不在本次修复范围)。
    """
    with patch("fcli.services.quote_service.logger"):
        yield


def _quote(code: str, price: float, data_type: str | None = None) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        change_percent=0.0,
        update_time=datetime(2026, 7, 21),
        market=Market.CN,
        type=AssetType.FUND,
        extra={"data_type": data_type} if data_type else {},
    )


def _asset(code: str, type_: AssetType = AssetType.FUND) -> Asset:
    return Asset(code=code, api_code=code, name=code, market=Market.CN, type=type_)


def _make_service(stock_single=None, fund_single=None, stock_all=None, fund_all=None):
    """构造 QuoteService, mock cache/cache_strategy/config/sources。"""
    config = MagicMock()
    config.datasource.quote_priority = ["eastmoney"]
    config.datasource.fallback_enabled = True

    cache = MagicMock()
    cache.async_get = AsyncMock(return_value=None)
    cache.async_set = AsyncMock()

    cache_strategy = MagicMock()
    cache_strategy.get_ttl = MagicMock(return_value=60)

    # side_effect 用同步函数返回 Quote (AsyncMock 会将其作为 await 结果)
    stock_source = MagicMock()
    stock_source.name = "eastmoney"
    stock_source.fetch_single = AsyncMock(side_effect=stock_single or (lambda a: None))
    stock_source.fetch_all = AsyncMock(side_effect=stock_all or (lambda assets: []))

    fund_source = MagicMock()
    fund_source.name = "fund_nav"
    fund_source.fetch_single = AsyncMock(side_effect=fund_single or (lambda a: None))
    fund_source.fetch_all = AsyncMock(side_effect=fund_all or (lambda assets: []))

    svc = QuoteService(
        cache=cache,
        config=config,
        http_client=MagicMock(),
        cache_strategy=cache_strategy,
        sources=[stock_source],
        fund_source=fund_source,
    )
    return svc, stock_source, fund_source


class TestFundRoutingSingle:
    async def test_listed_etf_uses_stock_source_not_nav(self):
        # 159612 场内 ETF → 股票源返回实时, 不应调用净值源
        def stock(a):
            return _quote(a.code, 19.8)

        svc, stock_src, fund_src = _make_service(stock_single=stock)
        q = await svc.fetch_single(_asset("159612"))
        assert q is not None and q.price == 19.8
        stock_src.fetch_single.assert_awaited()
        fund_src.fetch_single.assert_not_awaited()

    async def test_listed_prefix_but_otc_falls_back_to_nav(self):
        # 163806(16x 段但实为场外债基) → 股票源无数据 → 兜底净值源
        def stock(a):
            return None

        def fund(a):
            return _quote(a.code, 1.24, "daily_nav")

        svc, stock_src, fund_src = _make_service(stock_single=stock, fund_single=fund)
        q = await svc.fetch_single(_asset("163806"))
        assert q is not None and q.price == 1.24
        assert q.extra["data_type"] == "daily_nav"
        stock_src.fetch_single.assert_awaited()
        fund_src.fetch_single.assert_awaited()

    async def test_otc_fund_uses_nav_directly(self):
        # 003376 场外 → 不调股票源, 直接净值源
        def fund(a):
            return _quote(a.code, 1.37, "daily_nav")

        svc, stock_src, fund_src = _make_service(fund_single=fund)
        q = await svc.fetch_single(_asset("003376"))
        assert q is not None and q.price == 1.37
        stock_src.fetch_single.assert_not_awaited()
        fund_src.fetch_single.assert_awaited()

    async def test_listed_zero_price_falls_back_to_nav(self):
        # 场内段代码股票源返回 price=0(无效, 如 163806 实为场外债基) → 视无效, 兜底净值源
        def stock(a):
            return _quote(a.code, 0.0)

        def fund(a):
            return _quote(a.code, 1.24, "daily_nav")

        svc, _, _ = _make_service(stock_single=stock, fund_single=fund)
        q = await svc.fetch_single(_asset("163806"))
        assert q is not None and q.price == 1.24
        assert q.extra["data_type"] == "daily_nav"


class TestFundRoutingBatch:
    async def test_mixed_batch_routes_and_falls_back(self):
        # 混合: 159612(场内→股票), 003376(场外→净值), 163806(场内段场外→股票失败兜底净值)
        def stock_all(assets):
            return [_quote("159612", 19.8)]  # 股票源只拿到 159612

        def fund_all(assets):
            return [_quote(a.code, 1.0, "daily_nav") for a in assets]

        svc, _stock_src, _fund_src = _make_service(stock_all=stock_all, fund_all=fund_all)
        quotes = await svc.fetch_all([_asset("159612"), _asset("003376"), _asset("163806")])
        codes = {q.code for q in quotes}
        assert codes == {"159612", "003376", "163806"}
        by_code = {q.code: q for q in quotes}
        # 159612 走股票源无 data_type; 另两只走净值源 daily_nav
        assert by_code["159612"].extra.get("data_type") != "daily_nav"
        assert by_code["003376"].extra["data_type"] == "daily_nav"
        assert by_code["163806"].extra["data_type"] == "daily_nav"

    async def test_listed_zero_price_in_batch_falls_back_to_nav(self):
        # 批量: 163806 股票源返回 price=0(无效) → 移除并兜底净值
        def stock_all(assets):
            return [_quote("159612", 1.98), _quote("163806", 0.0)]

        def fund_all(assets):
            return [_quote(a.code, 1.24, "daily_nav") for a in assets]

        svc, _, _ = _make_service(stock_all=stock_all, fund_all=fund_all)
        quotes = await svc.fetch_all([_asset("159612"), _asset("163806")])
        by = {q.code: q for q in quotes}
        assert by["163806"].price == 1.24
        assert by["163806"].extra["data_type"] == "daily_nav"
        assert by["159612"].price == 1.98  # 股票实时价保留


class TestQuoteToDict:
    def test_includes_extra_data_type(self):
        # 净值 quote 的 data_type 必须随 cache 往返, 否则状态列误显示"实时"
        svc, _, _ = _make_service()
        d = svc._quote_to_dict(_quote("003376", 1.37, "daily_nav"))
        assert d["extra"] == {"data_type": "daily_nav"}

    def test_extra_defaults_empty_dict(self):
        svc, _, _ = _make_service()
        d = svc._quote_to_dict(_quote("159612", 1.98))
        assert d["extra"] == {}


class TestSaveQuoteTtl:
    async def test_daily_nav_uses_long_ttl(self):
        # 日净值一天只更新一次, 不应用盘内 fund 60s TTL(否则反复请求净值源)
        svc, _, _ = _make_service()  # cache_strategy.get_ttl 返回 60
        await svc._save_quote(_quote("003376", 1.37, "daily_nav"), "fund_source")
        ttl = svc._cache.async_set.call_args.args[2]
        assert ttl >= 3600

    async def test_realtime_uses_strategy_ttl(self):
        # 实时价(场内ETF)沿用 cache_strategy 的 TTL, 不延长
        svc, _, _ = _make_service()
        await svc._save_quote(_quote("159612", 1.98), "eastmoney")
        ttl = svc._cache.async_set.call_args.args[2]
        assert ttl == 60
