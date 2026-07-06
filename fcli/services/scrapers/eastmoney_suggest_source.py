"""东方财富搜索框 suggest API —— DB 未命中兜底数据源。

design.md §4.2：当 asset_master 表 ILIKE 查询结果不足（< 3 条）时，
通过本模块调用 eastmoney 搜索接口，把结果回写到 asset_master 再重查。

失败语义（R12）：suggest 失败不阻塞主搜索，返回 [] + logger.warning；
由调用方决定是否报错（design.md §9.5）。
"""

from __future__ import annotations

from typing import Any

from ...core.models import AssetMaster, AssetType, Market
from ...infra.http_client import HttpClient
from ...utils.logger import get_logger

logger = get_logger("fcli.scraper.eastmoney_suggest")


class EastmoneySuggestSource:
    """东方财富搜索框 suggest API —— DB 未命中兜底。

    API（researcher 实测 2026-07-02 确认）：
        URL:   https://searchapi.eastmoney.com/api/suggest/get
        Query: ?input=<keyword>&type=14&token=<token>&count=<limit>
        Resp:  {"QuotationCodeTable": {"Data": [...] | None}}

    token 是公开静态值（所有 eastmoney web 客户端共用，非用户凭证）。
    """

    SUGGEST_URL = "https://searchapi.eastmoney.com/api/suggest/get"
    SUGGEST_TOKEN = "D43BF722C8E33BDC906FB84D85E326E8"
    SUGGEST_TYPE = "14"  # 14 = 网址&股票&基金&指数混合

    def __init__(self, http_client: HttpClient):
        self._http = http_client

    async def suggest(self, keyword: str, limit: int = 10) -> list[AssetMaster]:
        """调用 eastmoney suggest API → 解析 → 返回 AssetMaster 列表。

        Args:
            keyword: 用户搜索词（代码或名称片段）。
            limit:   最多返回数（建议保持 ≤ 20，避免 API 截断）。

        Returns:
            AssetMaster 列表。无法识别的 Classify（债券 / 权证 / 未知）会被过滤。
            HTTP / 解析失败时返回 []，并 logger.warning（不抛出）。
        """
        if not keyword or not keyword.strip():
            return []

        params = {
            "input": keyword.strip(),
            "type": self.SUGGEST_TYPE,
            "token": self.SUGGEST_TOKEN,
            "count": max(1, min(int(limit), 50)),
        }

        try:
            resp = await self._http.fetch(self.SUGGEST_URL, params=params)
        except Exception as e:
            logger.warning("eastmoney suggest HTTP 失败 (keyword=%s): %s", keyword, e)
            return []

        if not resp or not isinstance(resp, dict):
            logger.warning("eastmoney suggest 返回非 dict (keyword=%s): %r", keyword, type(resp))
            return []

        data_items = self._extract_data_items(resp)
        if not data_items:
            # 空结果是合法的（用户搜了不存在的词），不记 warning
            return []

        results: list[AssetMaster] = []
        for item in data_items:
            asset = self._parse_item(item)
            if asset is not None:
                results.append(asset)

        return results

    @staticmethod
    def _extract_data_items(resp: dict[str, Any]) -> list[dict[str, Any]]:
        """从响应 JSON 提取 QuotationCodeTable.Data 列表（容错）。"""
        table = resp.get("QuotationCodeTable")
        if not isinstance(table, dict):
            return []
        data = table.get("Data")
        if not isinstance(data, list):
            return []
        return [d for d in data if isinstance(d, dict)]

    @staticmethod
    def _parse_item(item: dict[str, Any]) -> AssetMaster | None:
        """单条 Data item → AssetMaster。

        未知 Classify（债券 / 权证 / 期货 / 未知）返回 None，由调用方过滤。

        Mapping（design.md §4.2 实测确认）：
            Classify=AStock  MktNum=1(SH)/0(SZ) → STOCK/CN
            Classify=HK      MktNum=116         → STOCK/HK
            Classify=UsStock MktNum=105(NASDAQ)/100(NYSE) → STOCK/US
            Classify=Index   MktNum=1/0 → INDEX/CN；116 → INDEX/HK；105/100 → INDEX/US
            Classify=Fund    MktNum=0/1 → FUND/CN
        """
        classify = str(item.get("Classify", "")).strip()
        mkt_num_raw = item.get("MktNum")
        try:
            mkt_num = int(mkt_num_raw) if mkt_num_raw is not None else -1
        except (TypeError, ValueError):
            mkt_num = -1

        asset_type, market = _classify_to_type_market(classify, mkt_num)
        if asset_type is None or market is None:
            # 未知分类（债券/权证/期货/...）— 跳过，spec 只接收 STOCK/FUND/INDEX
            return None

        code = str(item.get("Code", "")).strip()
        name = str(item.get("Name", "")).strip()
        if not code or not name:
            return None

        extra: dict[str, Any] = {}
        if item.get("PinYin"):
            extra["pinyin"] = item["PinYin"]
        if item.get("SecurityTypeName"):
            extra["security_type_name"] = item["SecurityTypeName"]
        if item.get("QuoteID"):
            # 形如 1.600519 / 116.00700 / 105.AAPL —— 给 quote source 复用
            extra["quote_id"] = item["QuoteID"]

        return AssetMaster(
            code=code,
            name=name,
            asset_type=asset_type,
            market=market,
            source="eastmoney",
            extra=extra,
        )


def _classify_to_type_market(classify: str, mkt_num: int) -> tuple[AssetType | None, Market | None]:
    """Classify + MktNum → (AssetType, Market)。未知返回 (None, None)。"""
    classify_lower = classify.lower()
    if classify_lower == "astock":
        if mkt_num in (0, 1):
            return AssetType.STOCK, Market.CN
        return None, None
    if classify_lower == "hk":
        if mkt_num == 116:
            return AssetType.STOCK, Market.HK
        return None, None
    if classify_lower == "usstock":
        if mkt_num in (100, 105):
            return AssetType.STOCK, Market.US
        return None, None
    if classify_lower == "index":
        if mkt_num in (0, 1):
            return AssetType.INDEX, Market.CN
        if mkt_num == 116:
            return AssetType.INDEX, Market.HK
        if mkt_num in (100, 105):
            return AssetType.INDEX, Market.US
        # 其他市场的指数暂不支持，跳过
        return None, None
    if classify_lower == "fund":
        if mkt_num in (0, 1):
            return AssetType.FUND, Market.CN
        return None, None
    # 债券 / 权证 / 期货 / 未知 —— 不在本次搜索宇宙
    return None, None
