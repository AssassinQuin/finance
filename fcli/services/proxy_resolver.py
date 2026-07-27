"""场外基金 ETF 代理盘中估值合成器。

fundgz 实时估值下架后,对配置了代理 ETF 的场外基金:
  估算净值 = 基准净值 × (1 + 代理ETF今日涨跌幅)
合成 Quote 标记 ``extra.data_type='proxy_nav'``,由 quote_service 路由调用。
无映射 / 基准缺失 / 代理行情缺失 → 返回 None,交回 quote_service 兜底净值源(R12)。
"""

from __future__ import annotations

from datetime import date

from ..core.code_mapper import code_mapper
from ..core.config import Settings
from ..core.interfaces.source import QuoteSourceABC
from ..core.models import Asset, Quote
from ..core.stores.proxy_map import ProxyMapStore
from ..utils.logger import quote_logger as logger
from .scrapers.fund_nav_quote_source import FundNavQuoteSource

PROXY_DATA_TYPE = "proxy_nav"


class ProxyQuoteResolver:
    """基金 → 代理 ETF 估算净值合成。"""

    def __init__(
        self,
        proxy_map_store: ProxyMapStore,
        fund_nav_source: FundNavQuoteSource,
        sources: list[QuoteSourceABC],
        config: Settings,
    ) -> None:
        self._store = proxy_map_store
        self._fund_nav = fund_nav_source
        self._sources = sources
        self._config = config

    async def resolve_single(self, asset: Asset) -> Quote | None:
        etf_code = await self._store.get(asset.code)
        if not etf_code:
            return None
        try:
            base = await self._fund_nav.fetch_base_nav(asset)
            if base is None or base.nav <= 0:
                logger.warning(f"proxy: 基准净值缺失 {asset.code}")
                return None
            etf_quote = await self._fetch_etf_quote(etf_code)
            if etf_quote is None:
                logger.warning(f"proxy: 代理ETF行情缺失 {asset.code} → {etf_code}")
                return None
        except Exception as e:  # R12: 降级,不抛
            logger.warning(f"proxy resolve_single 失败 {asset.code}: {e}")
            return None
        return self._synthesize(asset, etf_code, base.nav, base.date, etf_quote)

    async def resolve_all(self, assets: list[Asset]) -> list[Quote]:
        """逐个解析。场外基金数量少,正确性优先(YAGNI,不做 ETF 去重批量)。"""
        results: list[Quote] = []
        for asset in assets:
            q = await self.resolve_single(asset)
            if q is not None:
                results.append(q)
        return results

    async def _fetch_etf_quote(self, etf_code: str) -> Quote | None:
        """按 quote_priority 取代理 ETF 实时行情,首个 price>0 的胜出。"""
        etf_asset = code_mapper.create_asset(etf_code)
        source_map = {s.name: s for s in self._sources}
        for name in self._config.datasource.quote_priority:
            source = source_map.get(name)
            if source is None:
                continue
            try:
                q = await source.fetch_single(etf_asset)
            except Exception as e:
                logger.warning(f"proxy: 源 {name} 取 {etf_code} 失败: {e}")
                continue
            if q is not None and q.price > 0:
                return q
        return None

    @staticmethod
    def _synthesize(asset: Asset, etf_code: str, base_nav: float, base_date: date, etf_quote: Quote) -> Quote:
        change = etf_quote.change_percent
        est_price = round(base_nav * (1 + change / 100), 4)
        return Quote(
            code=asset.code,
            name=asset.name,
            price=est_price,
            change_percent=change,
            update_time=etf_quote.update_time,
            market=asset.market,
            type=asset.type,
            extra={
                "data_type": PROXY_DATA_TYPE,
                "proxy_etf": etf_code,
                "base_nav": base_nav,
                "base_nav_date": base_date.isoformat(),
            },
        )
