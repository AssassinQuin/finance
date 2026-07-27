"""ProxyQuoteResolver 合成与降级测试。"""

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market, Quote
from fcli.core.stores.proxy_map import ProxyMapStore
from fcli.services.proxy_resolver import ProxyQuoteResolver
from fcli.services.scrapers.fund_nav_quote_source import NavPoint

# Sentinel: 区分"未传 etf_quote(用默认行情)"与"显式传 None(模拟行情缺失)"。
# 不用此哨位则 ``etf_quote if etf_quote is not None else _etf_quote()`` 会让
# test_etf_quote_missing_returns_none 永远拿到默认行情而非 None,失去测试意义。
_UNSET = object()


def _fund_asset(code: str = "000218") -> Asset:
    return Asset(code=code, api_code=code, name="黄金联接", market=Market.CN, type=AssetType.FUND)


def _etf_quote(change: float = -0.8) -> Quote:
    return Quote(
        code="518800",
        name="黄金ETF",
        price=5.123,
        change_percent=change,
        update_time=datetime(2026, 7, 27, 14, 30, tzinfo=timezone.utc),
        market=Market.CN,
        type=AssetType.FUND,
    )


def _make_resolver(store_get="518800", base_nav=3.1908, base_date=date(2026, 7, 23), etf_quote=_UNSET):
    store = MagicMock(spec=ProxyMapStore)
    store.get = AsyncMock(return_value=store_get)

    fund_nav = MagicMock()
    fund_nav.fetch_base_nav = AsyncMock(
        return_value=None if base_nav is None else NavPoint(nav=base_nav, date=base_date)
    )

    src = MagicMock()
    src.name = "eastmoney"
    src.fetch_single = AsyncMock(return_value=_etf_quote() if etf_quote is _UNSET else etf_quote)

    config = MagicMock()
    config.datasource.quote_priority = ["eastmoney"]
    return ProxyQuoteResolver(store, fund_nav, [src], config), store, fund_nav, src


class TestResolveSingle:
    async def test_synthesizes_estimated_nav(self):
        r, _, _, _ = _make_resolver(base_nav=3.1908, etf_quote=_etf_quote(change=-0.8))
        q = await r.resolve_single(_fund_asset())
        assert q is not None
        assert q.code == "000218"  # 保持基金 code
        assert q.change_percent == -0.8  # 代理 ETF 实时涨跌
        assert round(q.price, 4) == round(3.1908 * (1 - 0.008), 4)  # ≈ 3.1653
        assert q.extra["data_type"] == "proxy_nav"
        assert q.extra["proxy_etf"] == "518800"
        assert q.extra["base_nav"] == 3.1908
        assert q.type == AssetType.FUND

    async def test_no_mapping_returns_none(self):
        r, _, _, _ = _make_resolver(store_get=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_base_nav_missing_returns_none(self):
        r, _, _, _ = _make_resolver(base_nav=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_etf_quote_missing_returns_none(self):
        r, _, _, _ = _make_resolver(etf_quote=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_etf_price_zero_skipped_returns_none(self):
        zero_q = _etf_quote()
        zero_q.price = 0.0  # 非交易/停牌
        r, _, _, _ = _make_resolver(etf_quote=zero_q)
        assert await r.resolve_single(_fund_asset()) is None


class TestResolveAll:
    async def test_returns_only_resolved(self):
        r, _, _, _ = _make_resolver()
        assets = [_fund_asset("000218"), _fund_asset("003376")]
        # 第二只无映射
        r._store.get = AsyncMock(side_effect=["518800", None])
        results = await r.resolve_all(assets)
        assert len(results) == 1
        assert results[0].code == "000218"
