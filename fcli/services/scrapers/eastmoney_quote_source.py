"""东方财富行情数据源"""

import asyncio

from ...core.code_mapper import code_mapper
from ...core.config import Settings
from ...core.interfaces.source import QuoteSourceABC
from ...core.models import Asset, AssetType, Quote
from ...core.models.base import Market
from ...infra.http_client import HttpClient
from ...utils.calc import calc_change_percent
from ...utils.logger import quote_logger as logger
from ...utils.time_util import utcnow


class EastmoneyQuoteSource(QuoteSourceABC):
    """东方财富行情数据源"""

    def __init__(self, http_client: HttpClient, config: Settings):
        self._http_client = http_client
        self._config = config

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

        em = self._config.datasource.eastmoney
        url = em.quote_api_url
        params = {
            "secid": secid,
            "fields": em.SINGLE_FIELDS,
        }

        data = await self._http_client.fetch(url, params=params)

        if not data or not isinstance(data, dict) or data.get("rc") != 0 or not data.get("data"):
            return None

        d = data["data"]
        divisor = em.PRICE_DIVISOR

        price = float(d.get(em.F_SINGLE_PRICE, 0)) / divisor
        prev_close = float(d.get(em.F_SINGLE_PREV_CLOSE, 0)) / divisor

        return Quote(
            code=asset.code,
            name=asset.name,
            price=price,
            change_percent=calc_change_percent(price, prev_close),
            update_time=utcnow(),
            market=asset.market,
            type=asset.type,
            high=float(d.get(em.F_SINGLE_HIGH, 0)) / divisor if d.get(em.F_SINGLE_HIGH) else None,
            low=float(d.get(em.F_SINGLE_LOW, 0)) / divisor if d.get(em.F_SINGLE_LOW) else None,
            volume=float(d.get(em.F_SINGLE_VOLUME, 0))
            if d.get(em.F_SINGLE_VOLUME) and d.get(em.F_SINGLE_VOLUME) != "-"
            else None,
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
        """GLOBAL 市场批量行情（batch_quote_url，secid 由 code_mapper 组装）。"""
        secids = [code_mapper.to_eastmoney_secid(a.api_code, a.market) for a in assets]
        secids = [s for s in secids if s]
        if not secids:
            return []

        em = self._config.datasource.eastmoney
        url = em.batch_quote_url
        params = {
            "fltt": 2,
            "invt": 2,
            "secids": ",".join(secids),
            "fields": em.BATCH_FIELDS,
        }

        data = await self._http_client.fetch(url, params=params)

        if not data or not isinstance(data, dict) or data.get("rc") != 0 or not data.get("data"):
            return []

        quotes = []
        asset_map = {
            asset.api_code.split(".")[1] if "." in asset.api_code else asset.api_code: asset for asset in assets
        }

        for item in data["data"].get("diff", []):
            code = item.get(em.F_BATCH_CODE)
            if not code or code not in asset_map:
                continue

            asset = asset_map[code]
            price = float(item.get(em.F_BATCH_PRICE, 0)) if item.get(em.F_BATCH_PRICE) else 0.0
            change_percent = float(item.get(em.F_BATCH_CHANGE, 0)) if item.get(em.F_BATCH_CHANGE) else 0.0

            quotes.append(
                Quote(
                    code=asset.code,
                    name=item.get(em.F_BATCH_NAME, asset.name),
                    price=price,
                    change_percent=change_percent,
                    update_time=utcnow(),
                    market=asset.market,
                    type=asset.type,
                    high=float(item.get(em.F_BATCH_HIGH, 0)) if item.get(em.F_BATCH_HIGH) else None,
                    low=float(item.get(em.F_BATCH_LOW, 0)) if item.get(em.F_BATCH_LOW) else None,
                    volume=float(item.get(em.F_BATCH_VOLUME, 0))
                    if item.get(em.F_BATCH_VOLUME) and item.get(em.F_BATCH_VOLUME) != "-"
                    else None,
                )
            )

        return quotes
