"""DataKind 与 Quote.data_kind 字段测试。"""

from datetime import datetime

from fcli.core.models import AssetType, DataKind, Market, Quote


def _quote(**kw) -> Quote:
    base = {
        "code": "510300",
        "name": "沪深300ETF",
        "price": 4.0,
        "change_percent": 1.0,
        "update_time": datetime(2026, 10, 30, 14, 0),
        "market": Market.CN,
        "type": AssetType.FUND,
    }
    base.update(kw)
    return Quote(**base)


def test_quote_default_data_kind_is_realtime():
    assert _quote().data_kind is DataKind.REALTIME


def test_quote_accepts_explicit_data_kind():
    q = _quote(data_kind=DataKind.ESTIMATE)
    assert q.data_kind is DataKind.ESTIMATE
    assert q.data_kind.value == "estimate"


def test_data_kind_values_are_strings():
    assert {k.value for k in DataKind} == {"realtime", "estimate", "daily_nav"}
