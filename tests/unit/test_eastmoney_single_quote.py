"""EastmoneyQuoteSource 单只实时报价测试 — fltt=2 浮点口径（×10 回归防护）。

背景：push2 stock/get 不带 fltt 时返回按 10^小数位 缩放的整数，2 位小数股票 ÷100 恰好
正确，3 位小数 ETF（价位 <5 元的场内基金）÷100 被放大 10 倍（159612 显示 19.98）。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from fcli.models import Asset, AssetType, Market
from fcli.sources.eastmoney import EastmoneyQuoteSource
from fcli.times import now_for_market


def _make_source(payload: dict) -> EastmoneyQuoteSource:
    src = EastmoneyQuoteSource.__new__(EastmoneyQuoteSource)
    src._http_client = MagicMock()
    src._http_client.fetch = AsyncMock(return_value=payload)
    return src


def _cn_etf(code: str = "159612") -> Asset:
    return Asset(code=code, api_code=code, name=code, market=Market.CN, type=AssetType.FUND)


async def test_price_is_float_not_scaled():
    """fltt=2 返回真实浮点（1.997），不得再 ÷100（3 位小数 ETF 曾被放大 ×10）。"""
    payload = {"rc": 0, "data": {"f43": 1.997, "f60": 2.063, "f44": 2.071, "f45": 1.985, "f47": 123456}}
    src = _make_source(payload)
    q = await src.fetch_single(_cn_etf())
    assert q is not None
    assert q.price == 1.997
    assert q.change_percent == pytest.approx((1.997 / 2.063 - 1) * 100)


async def test_request_asks_for_float_values():
    """请求必须带 fltt=2（浮点口径），否则上游返回缩放整数。"""
    payload = {"rc": 0, "data": {"f43": 1.997, "f60": 2.063}}
    src = _make_source(payload)
    await src.fetch_single(_cn_etf())
    params = src._http_client.fetch.call_args.kwargs.get("params")
    assert params is not None and params.get("fltt") == 2


async def test_dash_fields_do_not_crash():
    """fltt=2 对缺失数值返回 '-'：价格有效时 high/low 置 None，不抛异常。"""
    payload = {"rc": 0, "data": {"f43": 1.997, "f60": 2.063, "f44": "-", "f45": "-", "f47": "-"}}
    src = _make_source(payload)
    q = await src.fetch_single(_cn_etf())
    assert q is not None and q.price == 1.997
    assert q.high is None and q.low is None and q.volume is None


async def test_update_time_is_market_local():
    """CN 资产 update_time 用市场本地时间（此前 utcnow 导致时间列显示 UTC 06:00）。"""
    payload = {"rc": 0, "data": {"f43": 1.997, "f60": 2.063}}
    src = _make_source(payload)
    q = await src.fetch_single(_cn_etf())
    assert q is not None
    assert isinstance(q.update_time, datetime)
    assert abs((q.update_time - now_for_market(Market.CN)).total_seconds()) < 5
