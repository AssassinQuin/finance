"""SourceRegistry 候选链测试。"""

from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market
from fcli.services.quote_registry import SourceRegistry


def _src(name: str, supported: bool) -> MagicMock:
    s = MagicMock()
    s.name = name
    s.supports = AsyncMock(return_value=supported)
    return s


def _asset(type_=AssetType.STOCK, code="600519") -> Asset:
    return Asset(code=code, api_code=code, name="x", market=Market.CN, type=type_)


async def test_candidates_filtered_by_supports_and_ordered_by_priority():
    em, sina, fund_nav = _src("eastmoney", True), _src("sina", True), _src("fund_nav", False)
    reg = SourceRegistry(sources=[sina, fund_nav, em], priority=["eastmoney", "sina", "fund_nav"])
    assert await reg.candidates(_asset()) == [em, sina]


async def test_otc_fund_gets_estimate_and_nav_chain():
    """场外基金：股票源 supports=False → 只剩估值/净值源。"""
    em, sina = _src("eastmoney", False), _src("sina", False)
    etf88, fund_nav = _src("etf88", True), _src("fund_nav", True)
    reg = SourceRegistry([em, sina, etf88, fund_nav], ["eastmoney", "sina", "etf88", "fund_nav"])
    assert await reg.candidates(_asset(type_=AssetType.FUND, code="007605")) == [etf88, fund_nav]


async def test_unlisted_source_goes_to_tail_not_dropped():
    extra = _src("ghost", True)
    em = _src("eastmoney", True)
    reg = SourceRegistry([extra, em], ["eastmoney"])
    assert await reg.candidates(_asset()) == [em, extra]


async def test_empty_registry_returns_empty():
    reg = SourceRegistry([], [])
    assert await reg.candidates(_asset()) == []
