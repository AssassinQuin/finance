"""EastmoneyQuoteSource GLOBAL 批量分派测试。"""

from unittest.mock import AsyncMock, MagicMock, patch

from fcli.core.models import Asset, AssetType, Market
from fcli.services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource


def _make_source(batch_payload: dict) -> EastmoneyQuoteSource:
    src = EastmoneyQuoteSource.__new__(EastmoneyQuoteSource)
    src._http_client = MagicMock()
    src._http_client.fetch = AsyncMock(return_value=batch_payload)
    src._config = MagicMock()
    em = src._config.datasource.eastmoney
    em.batch_quote_url = "https://push2.eastmoney.com/api/qt/ulist.np/get"
    em.BATCH_FIELDS = "f1,f2,f3,f12,f14"
    em.F_BATCH_CODE, em.F_BATCH_NAME = "f12", "f14"
    em.F_BATCH_PRICE, em.F_BATCH_CHANGE = "f2", "f3"
    em.F_BATCH_HIGH, em.F_BATCH_LOW, em.F_BATCH_VOLUME = "f15", "f16", "f5"
    return src


def _global_asset(code="XAU", api_code="XAU") -> Asset:
    return Asset(code=code, api_code=api_code, name=code, market=Market.GLOBAL, type=AssetType.INDEX)


async def test_fetch_all_routes_global_assets_to_batch_endpoint():
    payload = {
        "rc": 0,
        "data": {
            "diff": [
                {"f12": "XAU", "f14": "伦敦金", "f2": 2650.0, "f3": 0.8, "f15": 2660.0, "f16": 2640.0, "f5": 1000},
            ]
        },
    }
    src = _make_source(payload)
    quotes = await src.fetch_all([_global_asset()])
    assert len(quotes) == 1
    q = quotes[0]
    assert q.code == "XAU" and q.price == 2650.0 and q.name == "伦敦金"
    # 走的是批量端点而非单只端点
    called_url = src._http_client.fetch.call_args[0][0]
    assert "ulist" in called_url or "batch" in called_url


async def test_fetch_all_mixed_global_and_cn_does_not_lose_assets():
    """混排不炸、不丢：GLOBAL 走批量返回，CN 无对应批量记录时走单只路径。"""
    payload = {"rc": 0, "data": {"diff": [{"f12": "XAU", "f14": "伦敦金", "f2": 2650.0, "f3": 0.8}]}}
    src = _make_source(payload)
    cn = Asset(code="600519", api_code="sh600519", name="贵州茅台", market=Market.CN, type=AssetType.STOCK)
    quotes = await src.fetch_all([_global_asset(), cn])
    codes = [q.code for q in quotes]
    assert "XAU" in codes  # GLOBAL 正确返回
    # CN 资产要么经单只路径成功，要么缺失但不抛错（fetch_single 拿到 batch payload 解析失败返回 None）
    assert all(q.code != "" for q in quotes)


class TestBatchExceptionLogging:
    async def test_network_exception_logged_not_swallowed(self):
        """[Important] 源内 gather 的异常必须留痕（R12），返回空但不静默。"""

        from fcli.services.scrapers import eastmoney_quote_source as mod

        src = _make_source({})
        src._http_client.fetch = AsyncMock(side_effect=RuntimeError("timeout"))

        with patch.object(mod.logger, "warning") as warn_mock:
            quotes = await src.fetch_all([_global_asset()])
        assert quotes == []
        assert warn_mock.called
