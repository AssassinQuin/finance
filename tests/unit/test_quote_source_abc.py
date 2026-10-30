"""QuoteSourceABC 能力声明接口测试。"""

from datetime import datetime

from fcli.core.interfaces.source import QuoteSourceABC
from fcli.core.models import Asset, AssetType, DataKind, Market, Quote


class _StubSource(QuoteSourceABC):
    @property
    def name(self) -> str:
        return "stub"

    async def fetch_single(self, asset):
        return None

    async def fetch_all(self, assets):
        return []


def _asset(code="510300", type_=AssetType.FUND) -> Asset:
    return Asset(code=code, api_code=f"of{code}", name="x", market=Market.CN, type=type_)


def _quote(price=4.0, **kw) -> Quote:
    base = {
        "code": "510300",
        "name": "沪深300ETF",
        "price": price,
        "change_percent": 1.0,
        "update_time": datetime(2026, 10, 30, 14, 0),
        "market": Market.CN,
        "type": AssetType.FUND,
    }
    base.update(kw)
    return Quote(**base)


def test_default_data_kinds_is_realtime():
    assert _StubSource().data_kinds == {DataKind.REALTIME}


async def test_default_supports_all_assets():
    assert await _StubSource().supports(_asset()) is True


def test_validate_rejects_zero_price():
    """163806 语义：eastmoney 对场外基金返回 price=0 必须被拒。"""
    assert _StubSource().validate(_quote(price=0.0)) is False
    assert _StubSource().validate(_quote(price=-1.0)) is False


def test_validate_accepts_normal_quote():
    assert _StubSource().validate(_quote()) is True


def test_validate_rejects_missing_identity():
    assert _StubSource().validate(_quote(name="")) is False
