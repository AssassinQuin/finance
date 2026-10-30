"""Etf88EstimateSource 测试（fixture 用 2026-10-30 实测响应结构）。"""

from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, DataKind, Market
from fcli.services.scrapers.etf88_estimate_source import Etf88EstimateSource

_VALID = {
    "code": 200,
    "successcode": 1,
    "datalength": 1,
    "page": 1,
    "data": [
        {
            "fundcode": "007605",
            "fundname": "嘉实沪深300红利低波动ETF联接A",
            "gzdate": "2026-10-30",
            "gztime": "13:11",
            "gzprice": "1.6270",
            "gzzf": "0.06",
            "sjzf": "---",
            "pld": "---",
            "gzrisk_level": "---",
            "gzrisk_reasons": [],
            "using_alt_estimate": False,
            "strategy_type_name": "权益被动型",
        }
    ],
}


def _fund(code: str) -> Asset:
    return Asset(code=code, api_code=code, name="x", market=Market.CN, type=AssetType.FUND)


def _source(payload) -> Etf88EstimateSource:
    src = Etf88EstimateSource.__new__(Etf88EstimateSource)
    src._http_client = MagicMock()
    src._http_client.fetch = AsyncMock(return_value=payload)
    src._config = MagicMock()
    src._config.datasource.etf88.guzhi_url = "https://www.etf88.com/fundcode/getfundguzhi"
    return src


async def test_supports_fund_only():
    src = _source(_VALID)
    assert await src.supports(_fund("007605")) is True


async def test_fetch_single_builds_estimate_quote():
    q = await _source(_VALID).fetch_single(_fund("007605"))
    assert q is not None
    assert q.price == 1.6270
    assert q.change_percent == 0.06
    assert q.data_kind is DataKind.ESTIMATE
    assert q.name == "嘉实沪深300红利低波动ETF联接A"
    assert q.extra["strategy"] == "权益被动型"
    assert q.extra["alt_model"] is False
    assert q.update_time.month == 10 and q.update_time.day == 30  # 由 gzdate+gztime 构造
    assert q.update_time.hour == 13 and q.update_time.minute == 11


async def test_missing_record_returns_none():
    payload = {**_VALID, "data": [], "datalength": 0}
    assert await _source(payload).fetch_single(_fund("999999")) is None


async def test_unparseable_price_returns_none():
    """Review Focus #2：gzprice 异常值（'---' 哨兵）防御。"""
    bad = {**_VALID, "data": [{**_VALID["data"][0], "gzprice": "---"}]}
    assert await _source(bad).fetch_single(_fund("007605")) is None


async def test_stale_gzdate_returns_none():
    """估值日期距今天 >10 天视为失效（停更/长假防护）。"""
    stale = {**_VALID, "data": [{**_VALID["data"][0], "gzdate": "2026-01-01"}]}
    assert await _source(stale).fetch_single(_fund("007605")) is None


async def test_fetch_all_collects_valid_quotes():
    src = _source(_VALID)
    quotes = await src.fetch_all([_fund("007605"), _fund("007606")])
    assert [q.code for q in quotes] == ["007605"]  # 同 payload 下第二只无记录


class TestNegativeChange:
    async def test_negative_gzzf_preserved(self):
        """[Critical] 盘中下跌：gzzf 为负不得清零为 0.00%。"""
        payload = {**_VALID, "data": [{**_VALID["data"][0], "gzzf": "-0.55"}]}
        q = await _source(payload).fetch_single(_fund("007605"))
        assert q is not None
        assert q.change_percent == -0.55
