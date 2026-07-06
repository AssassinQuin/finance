"""EastmoneySuggestSource 单元测试 —— design.md §4.2 实测响应映射。

覆盖：
- 5 大 Classify（AStock / HK / UsStock / Index / Fund）的 MktNum → market 解析
- 未知 Classify（债券 / 权证）过滤
- HTTP 失败 / 非 dict 响应 / 空 Data → 返回 [] + 不抛出
- keyword 空字符串保护
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from fcli.core.models import AssetType, Market
from fcli.services.scrapers.eastmoney_suggest_source import EastmoneySuggestSource


def _make_source(fetch_return=None, fetch_raises=None) -> EastmoneySuggestSource:
    """构造一个带 mock http_client 的 source。

    fetch_return: http.fetch 的返回值（dict / None / list 等）。
    fetch_raises: 若设置，http.fetch 会抛出该异常。
    """
    http = MagicMock()
    if fetch_raises is not None:
        http.fetch = AsyncMock(side_effect=fetch_raises)
    else:
        http.fetch = AsyncMock(return_value=fetch_return)
    return EastmoneySuggestSource(http_client=http)


def _item(code: str, name: str, classify: str, mkt_num: int, **extra) -> dict:
    """构造 eastmoney Data 单条响应。"""
    item = {"Code": code, "Name": name, "Classify": classify, "MktNum": mkt_num}
    item.update(extra)
    return item


def _resp(items: list[dict] | None) -> dict:
    """构造完整响应 JSON。"""
    return {"QuotationCodeTable": {"Data": items}}


class TestSuggestParsing:
    """分类映射 —— design.md §4.2 实测表。"""

    @pytest.mark.asyncio
    async def test_suggest_parses_a_stock(self) -> None:
        """AStock MktNum=1 (SH) → STOCK / CN，且 QuoteID 进 extra。"""
        source = _make_source(
            fetch_return=_resp([_item("600519", "贵州茅台", "AStock", 1, QuoteID="1.600519", PinYin="gzmt")])
        )
        results = await source.suggest("茅台", limit=5)

        assert len(results) == 1
        a = results[0]
        assert a.code == "600519"
        assert a.name == "贵州茅台"
        assert a.asset_type is AssetType.STOCK
        assert a.market is Market.CN
        assert a.source == "eastmoney"
        assert a.extra.get("pinyin") == "gzmt"
        assert a.extra.get("quote_id") == "1.600519"

    @pytest.mark.asyncio
    async def test_suggest_parses_a_stock_sz(self) -> None:
        """AStock MktNum=0 (SZ) → STOCK / CN。"""
        source = _make_source(fetch_return=_resp([_item("000001", "平安银行", "AStock", 0)]))
        results = await source.suggest("000001")
        assert len(results) == 1
        assert results[0].market is Market.CN
        assert results[0].asset_type is AssetType.STOCK

    @pytest.mark.asyncio
    async def test_suggest_parses_index(self) -> None:
        """Index MktNum=1 → INDEX / CN。"""
        source = _make_source(fetch_return=_resp([_item("000300", "沪深300", "Index", 1, QuoteID="1.000300")]))
        results = await source.suggest("沪深300")
        assert len(results) == 1
        a = results[0]
        assert a.asset_type is AssetType.INDEX
        assert a.market is Market.CN
        assert a.extra.get("quote_id") == "1.000300"

    @pytest.mark.asyncio
    async def test_suggest_parses_us_stock(self) -> None:
        """UsStock MktNum=105 (NASDAQ) → STOCK / US。"""
        source = _make_source(fetch_return=_resp([_item("AAPL", "苹果", "UsStock", 105, QuoteID="105.AAPL")]))
        results = await source.suggest("AAPL")
        assert len(results) == 1
        a = results[0]
        assert a.asset_type is AssetType.STOCK
        assert a.market is Market.US

    @pytest.mark.asyncio
    async def test_suggest_parses_us_stock_nyse(self) -> None:
        """UsStock MktNum=100 (NYSE) → STOCK / US。"""
        source = _make_source(fetch_return=_resp([_item("BRK.A", "伯克希尔哈撒韦", "UsStock", 100)]))
        results = await source.suggest("BRK")
        assert len(results) == 1
        assert results[0].market is Market.US

    @pytest.mark.asyncio
    async def test_suggest_parses_hk_stock(self) -> None:
        """HK MktNum=116 → STOCK / HK。"""
        source = _make_source(fetch_return=_resp([_item("00700", "腾讯控股", "HK", 116, QuoteID="116.00700")]))
        results = await source.suggest("腾讯")
        assert len(results) == 1
        a = results[0]
        assert a.asset_type is AssetType.STOCK
        assert a.market is Market.HK

    @pytest.mark.asyncio
    async def test_suggest_parses_fund(self) -> None:
        """Fund MktNum=0 → FUND / CN。"""
        source = _make_source(fetch_return=_resp([_item("161725", "白酒基金LOF", "Fund", 0)]))
        results = await source.suggest("161725")
        assert len(results) == 1
        a = results[0]
        assert a.asset_type is AssetType.FUND
        assert a.market is Market.CN

    @pytest.mark.asyncio
    async def test_suggest_parses_index_hk(self) -> None:
        """Index MktNum=116 → INDEX / HK（HSI）。"""
        source = _make_source(fetch_return=_resp([_item("HSI", "恒生指数", "Index", 116)]))
        results = await source.suggest("HSI")
        assert len(results) == 1
        assert results[0].asset_type is AssetType.INDEX
        assert results[0].market is Market.HK

    @pytest.mark.asyncio
    async def test_suggest_parses_index_us(self) -> None:
        """Index MktNum=100 (NYSE) → INDEX / US（SPX / DJI）。"""
        source = _make_source(fetch_return=_resp([_item("SPX", "标普500", "Index", 100)]))
        results = await source.suggest("SPX")
        assert len(results) == 1
        assert results[0].market is Market.US
        assert results[0].asset_type is AssetType.INDEX


class TestSuggestFiltering:
    """未知分类过滤 —— spec 只接收 STOCK / FUND / INDEX。"""

    @pytest.mark.asyncio
    async def test_suggest_skips_unknown_classify(self) -> None:
        """债券 / 权证 / 期货 等不在搜索宇宙的 Classify 必须过滤。"""
        source = _make_source(
            fetch_return=_resp(
                [
                    _item("600519", "贵州茅台", "AStock", 1),
                    _item("019547", "国债ETF", "Bond", 0),  # 债券
                    _item("510050C", "50ETF认购", "Option", 1),  # 期权
                    _item("IF2406", "沪深300期货", "Future", 1),  # 期货
                    _item("UNKNOWN", "未知类型", "FooBar", 99),
                ]
            )
        )
        results = await source.suggest("test")

        assert len(results) == 1
        assert results[0].code == "600519"

    @pytest.mark.asyncio
    async def test_suggest_skips_invalid_mkt_num(self) -> None:
        """Classify 已知但 MktNum 不在映射表 → 跳过（不静默成功，R12）。"""
        source = _make_source(
            fetch_return=_resp(
                [
                    _item("600519", "贵州茅台", "AStock", 999),  # MktNum 不合法
                    _item("600519", "贵州茅台", "AStock", 1),
                ]
            )
        )
        results = await source.suggest("茅台")
        # 第一条被过滤，第二条保留
        assert len(results) == 1
        assert results[0].code == "600519"

    @pytest.mark.asyncio
    async def test_suggest_skips_missing_code_or_name(self) -> None:
        """Code / Name 缺失 → 跳过。"""
        source = _make_source(
            fetch_return=_resp(
                [
                    {"Code": "", "Name": "无名", "Classify": "AStock", "MktNum": 1},
                    {"Code": "600519", "Name": "", "Classify": "AStock", "MktNum": 1},
                    {"Code": "600519", "Name": "贵州茅台", "Classify": "AStock", "MktNum": 1},
                ]
            )
        )
        results = await source.suggest("test")
        assert len(results) == 1


class TestSuggestErrorHandling:
    """失败语义 (R12)：不抛出，返回 [] + log warning。"""

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_http_error(self) -> None:
        """HTTP 异常 → 返回 [] 不抛出。"""
        source = _make_source(fetch_raises=RuntimeError("HTTP 500"))
        results = await source.suggest("茅台")
        assert results == []

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_non_dict_response(self) -> None:
        source = _make_source(fetch_return="not a dict")
        results = await source.suggest("茅台")
        assert results == []

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_none_response(self) -> None:
        source = _make_source(fetch_return=None)
        results = await source.suggest("茅台")
        assert results == []

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_missing_quotation_table(self) -> None:
        """响应缺 QuotationCodeTable 字段 → []。"""
        source = _make_source(fetch_return={"Other": {}})
        results = await source.suggest("茅台")
        assert results == []

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_null_data(self) -> None:
        """Data 字段为 None（用户搜了不存在的词）→ 静默返回 []。"""
        source = _make_source(fetch_return=_resp(None))
        results = await source.suggest("xxxxxxx")
        assert results == []

    @pytest.mark.asyncio
    async def test_suggest_returns_empty_on_empty_keyword(self) -> None:
        """空 keyword 保护：不发 HTTP，直接返回 []。"""
        http = MagicMock()
        http.fetch = AsyncMock()
        source = EastmoneySuggestSource(http_client=http)

        assert await source.suggest("") == []
        assert await source.suggest("   ") == []
        http.fetch.assert_not_called()


class TestSuggestRequestParams:
    """确保调用 eastmoney 时使用了正确的 token / type / count 参数。"""

    @pytest.mark.asyncio
    async def test_suggest_uses_correct_params(self) -> None:
        """验证 URL 参数：input / type=14 / token / count=limit。"""
        source = _make_source(fetch_return=_resp([]))
        await source.suggest("茅台", limit=8)

        source._http.fetch.assert_awaited_once()  # type: ignore[attr-defined]
        call_args = source._http.fetch.call_args  # type: ignore[attr-defined]
        url = call_args.args[0] if call_args.args else call_args.kwargs.get("url")
        params = call_args.kwargs.get("params")

        assert url == EastmoneySuggestSource.SUGGEST_URL
        assert params is not None
        assert params["input"] == "茅台"
        assert params["type"] == "14"
        assert params["token"] == EastmoneySuggestSource.SUGGEST_TOKEN
        assert params["count"] == 8

    @pytest.mark.asyncio
    async def test_suggest_limit_clamped(self) -> None:
        """limit > 50 截到 50；limit < 1 提到 1（防 API 报错）。"""
        source = _make_source(fetch_return=_resp([]))

        await source.suggest("test", limit=999)
        params = source._http.fetch.call_args.kwargs["params"]  # type: ignore[attr-defined]
        assert params["count"] == 50

        await source.suggest("test", limit=0)
        params = source._http.fetch.call_args.kwargs["params"]  # type: ignore[attr-defined]
        assert params["count"] == 1
