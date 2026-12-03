"""东方财富行情数据源"""

import asyncio

from fcli.calc import calc_change_percent
from fcli.codemap import code_mapper
from fcli.http import HttpClient
from fcli.logger import quote_logger as logger
from fcli.models import Asset, AssetType, Market, Quote
from fcli.sources.base import QuoteSourceABC
from fcli.times import now_for_market

# ── 东财接口常量（v6：URL/字段不再进配置）──
QUOTE_API_URL = "https://push2.eastmoney.com/api/qt/stock/get"
BATCH_QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
SINGLE_FIELDS = "f43,f44,f45,f46,f47,f48,f57,f58,f60,f107"
BATCH_FIELDS = "f1,f2,f3,f4,f12,f14,f15,f16,f17,f18,f43,f47,f48"
F_SINGLE_PRICE, F_SINGLE_PREV_CLOSE = "f43", "f60"
F_SINGLE_HIGH, F_SINGLE_LOW, F_SINGLE_VOLUME = "f44", "f45", "f47"
F_BATCH_CODE, F_BATCH_NAME, F_BATCH_PRICE, F_BATCH_CHANGE = "f12", "f14", "f2", "f3"
F_BATCH_HIGH, F_BATCH_LOW, F_BATCH_VOLUME = "f17", "f18", "f47"


def _float_or_none(value: object) -> float | None:
    """fltt=2 浮点口径；停牌/无值字段返回 '-' 时置 None。"""
    if not isinstance(value, int | float | str):
        return None
    if value in ("", "-"):
        return None
    return float(value)


class EastmoneyQuoteSource(QuoteSourceABC):
    """东方财富行情数据源"""

    def __init__(self, http_client: HttpClient):
        self._http_client = http_client

    @property
    def name(self) -> str:
        return "eastmoney"

    async def supports(self, asset: Asset) -> bool:
        """场内资产（含 ETF/LOF）走股票行情；场外基金不支持。"""
        if asset.type != AssetType.FUND:
            return True
        return code_mapper.is_likely_listed(asset.code)

    async def fetch_single(self, asset: Asset) -> Quote | None:
        secid = code_mapper.to_eastmoney_secid(asset.api_code, asset.market)
        if not secid:
            return None

        url = QUOTE_API_URL
        params = {
            "secid": secid,
            "fields": SINGLE_FIELDS,
            # fltt=2 → 返回真实浮点。不带 fltt 时返回按 10^小数位 缩放的整数，
            # 3 位小数 ETF（价位 <5 元）÷100 会被放大 10 倍。
            "fltt": 2,
        }

        data = await self._http_client.fetch(url, params=params)

        if not data or not isinstance(data, dict) or data.get("rc") != 0 or not data.get("data"):
            return None

        d = data["data"]
        price = _float_or_none(d.get(F_SINGLE_PRICE))
        prev_close = _float_or_none(d.get(F_SINGLE_PREV_CLOSE))
        if price is None or price <= 0 or prev_close is None or prev_close <= 0:
            return None

        return Quote(
            code=asset.code,
            name=asset.name,
            price=price,
            change_percent=calc_change_percent(price, prev_close),
            update_time=now_for_market(asset.market),
            market=asset.market,
            type=asset.type,
            high=_float_or_none(d.get(F_SINGLE_HIGH)),
            low=_float_or_none(d.get(F_SINGLE_LOW)),
            volume=_float_or_none(d.get(F_SINGLE_VOLUME)),
        )

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        """GLOBAL 资产走批量端点，其余逐只并发。"""
        global_assets = [a for a in assets if a.market == Market.GLOBAL]
        rest = [a for a in assets if a.market != Market.GLOBAL]

        tasks = []
        if global_assets:
            tasks.append(self._fetch_global_batch(global_assets))
        if rest:
            tasks.append(self._fetch_singles(rest))

        results = await asyncio.gather(*tasks, return_exceptions=True)
        quotes: list[Quote] = []
        for r in results:
            if isinstance(r, list):
                quotes.extend(r)
            elif isinstance(r, Exception):
                logger.warning(f"eastmoney batch task failed: {r}")
        return quotes

    async def _fetch_singles(self, assets: list[Asset]) -> list[Quote]:
        results = await asyncio.gather(
            *[self.fetch_single(a) for a in assets],
            return_exceptions=True,
        )
        quotes: list[Quote] = []
        for asset, r in zip(assets, results, strict=True):
            if isinstance(r, Quote):
                quotes.append(r)
            elif isinstance(r, Exception):
                logger.warning(f"eastmoney fetch_single failed for {asset.code}: {r}")
        return quotes

    async def _fetch_global_batch(self, assets: list[Asset]) -> list[Quote]:
        """GLOBAL 市场批量行情（BATCH_QUOTE_URL，secid 由 code_mapper 组装）。"""
        secids = [code_mapper.to_eastmoney_secid(a.api_code, a.market) for a in assets]
        secids = [s for s in secids if s]
        if not secids:
            return []

        url = BATCH_QUOTE_URL
        params = {
            "fltt": 2,
            "invt": 2,
            "secids": ",".join(secids),
            "fields": BATCH_FIELDS,
        }

        data = await self._http_client.fetch(url, params=params)

        if not data or not isinstance(data, dict) or data.get("rc") != 0 or not data.get("data"):
            return []

        quotes = []
        asset_map = {
            asset.api_code.split(".")[1] if "." in asset.api_code else asset.api_code: asset for asset in assets
        }

        for item in data["data"].get("diff", []):
            code = item.get(F_BATCH_CODE)
            if not code or code not in asset_map:
                continue

            asset = asset_map[code]
            price = float(item.get(F_BATCH_PRICE, 0)) if item.get(F_BATCH_PRICE) else 0.0
            change_percent = float(item.get(F_BATCH_CHANGE, 0)) if item.get(F_BATCH_CHANGE) else 0.0

            quotes.append(
                Quote(
                    code=asset.code,
                    name=item.get(F_BATCH_NAME, asset.name),
                    price=price,
                    change_percent=change_percent,
                    update_time=now_for_market(asset.market),
                    market=asset.market,
                    type=asset.type,
                    high=float(item.get(F_BATCH_HIGH, 0)) if item.get(F_BATCH_HIGH) else None,
                    low=float(item.get(F_BATCH_LOW, 0)) if item.get(F_BATCH_LOW) else None,
                    volume=float(item.get(F_BATCH_VOLUME, 0))
                    if item.get(F_BATCH_VOLUME) and item.get(F_BATCH_VOLUME) != "-"
                    else None,
                )
            )

        return quotes
