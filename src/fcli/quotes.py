"""Quote Service - 行情查询编排器（注册表架构）

重构说明（V5.1 quote-source-registry）:
- 源的选用交给 SourceRegistry（supports 过滤 + 配置优先序）
- 单只与批量共用同一候选链逻辑；内容 validate 不过即落下一源
- fund_source 特殊参数与 GLOBAL 批量内联代码已删除（后者移入 EastmoneyQuoteSource）
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from fcli.cache import AssetTypeCacheStrategy, CacheABC, CacheStrategyBase, FileCache
from fcli.config import Settings
from fcli.http import HttpClient, http_client
from fcli.logger import LogContext
from fcli.logger import quote_logger as logger
from fcli.models import Asset, DataKind, Quote
from fcli.sources import (
    EastmoneyQuoteSource,
    Etf88EstimateSource,
    FundNavQuoteSource,
    QuoteSourceABC,
    SinaQuoteSource,
)
from fcli.times import is_trading_hours

_SCHEMA_ALERT_THRESHOLD = 3


class QuoteService:
    """行情查询编排器。

    Args:
        cache: 缓存实例 (CacheABC)
        config: 配置实例 (Settings)
        http_client: HTTP 客户端实例 (HttpClient)
        cache_strategy: 缓存策略实例 (CacheStrategyBase)
        registry: 行情源注册表 (SourceRegistry)
    """

    def __init__(
        self,
        cache: CacheABC,
        config: Settings,
        http_client: HttpClient,
        cache_strategy: CacheStrategyBase,
        registry: SourceRegistry,
    ):
        self._cache = cache
        self._config = config
        self._http_client = http_client
        self._cache_strategy = cache_strategy
        self._registry = registry
        # source.name -> 连续 schema 失败数（上游改版观测，spec §4）
        self._schema_failures: dict[str, int] = {}

    # -----------------------------------------------------------------
    # 对外入口
    # -----------------------------------------------------------------

    async def fetch_single(self, asset: Asset) -> Quote | None:
        cached = await self._cache.async_get(f"quote:{asset.code}")
        if cached:
            self._log_cache_hit(asset)
            return self._from_cache(cached)
        return await self._fetch_via_chain(asset)

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        quotes: list[Quote] = []
        remaining: list[Asset] = []

        for asset in assets:
            cached = await self._cache.async_get(f"quote:{asset.code}")
            if cached:
                self._log_cache_hit(asset)
                quotes.append(self._from_cache(cached))
            else:
                remaining.append(asset)

        if not remaining:
            return quotes

        # 按候选链分组：同链资产共享一次逐源批量流程
        groups: dict[tuple[str, ...], tuple[list, list[Asset]]] = {}
        for asset in remaining:
            chain = await self._registry.candidates(asset)
            key = tuple(s.name for s in chain)
            if key not in groups:
                groups[key] = (chain, [])
            groups[key][1].append(asset)

        results = await asyncio.gather(
            *[self._fetch_group(chain, group_assets) for chain, group_assets in groups.values()],
            return_exceptions=True,
        )
        for r in results:
            if isinstance(r, list):
                quotes.extend(r)
            elif isinstance(r, Exception):
                logger.warning(f"Batch fetch failed: {r}")

        return quotes

    # -----------------------------------------------------------------
    # 链式获取
    # -----------------------------------------------------------------

    async def _fetch_via_chain(self, asset: Asset) -> Quote | None:
        for source in await self._registry.candidates(asset):
            try:
                quote = await source.fetch_single(asset)
            except Exception as e:
                logger.warning(f"Source {source.name} failed for {asset.code}: {e}")
                if not self._config.fallback_enabled:
                    raise
                continue
            if quote is None or not source.validate(quote):
                self._note_schema_failure(source, asset)
                continue
            self._schema_failures.pop(source.name, None)
            return await self._save_quote(quote, source.name)

        logger.warning(f"Quote chain exhausted for {asset.code} (no source produced a valid quote)")
        return None

    async def _fetch_group(self, chain: list, assets: list[Asset]) -> list[Quote]:
        """组内逐源批量：每源取回的资产从 pending 移除，无效/缺失资产落下一源。

        已取到的结果逐源即时写缓存并保留——后续源异常不丢弃（R12）。
        """
        fetched: list[Quote] = []
        pending = list(assets)

        for source in chain:
            if not pending:
                break
            try:
                got = await source.fetch_all(pending)
            except Exception as e:
                # 已取结果必须保留：记 error 并返回部分数据，不因单源异常丢整组
                logger.error(f"Source {source.name} batch failed ({[a.code for a in pending]}): {e}")
                if not self._config.fallback_enabled:
                    return fetched
                continue

            valid: list[Quote] = []
            had_invalid = False
            for quote in got:
                if source.validate(quote):
                    valid.append(quote)
                else:
                    had_invalid = True
            if had_invalid:
                self._note_schema_failure(source, pending[0])

            if valid:
                self._schema_failures.pop(source.name, None)
                fetched.extend(valid)
                for quote in valid:
                    await self._save_quote(quote, source.name)
                got_codes = {q.code for q in valid}
                pending = [a for a in pending if a.code not in got_codes]

        if pending:
            logger.warning(f"Quote chain exhausted for {[a.code for a in pending]} (no source produced a valid quote)")
        return fetched

    def _note_schema_failure(self, source, asset) -> None:
        n = self._schema_failures.get(source.name, 0) + 1
        self._schema_failures[source.name] = n
        if n >= _SCHEMA_ALERT_THRESHOLD:
            logger.error(f"Source {source.name} returned invalid quotes {n}x in a row — upstream changed?")
        else:
            logger.warning(f"Source {source.name} invalid quote for {asset.code} (streak {n})")

    # -----------------------------------------------------------------
    # 缓存
    # -----------------------------------------------------------------

    def _from_cache(self, data: dict) -> Quote:
        """旧缓存 extra['data_type'] → data_kind 兼容映射（spec §6）。"""
        if "data_kind" not in data and data.get("extra", {}).get("data_type") == "daily_nav":
            data = {**data, "data_kind": DataKind.DAILY_NAV}
        return Quote(**data)

    def _log_cache_hit(self, asset: Asset) -> None:
        in_trading = is_trading_hours(asset.market)
        logger.debug(
            "Cache hit (trading hours)" if in_trading else "Cache hit (non-trading hours)",
            context=LogContext(operation="cache_lookup", code=asset.code, market=asset.market.value, cache_hit=True),
        )

    async def _save_quote(self, quote: Quote, source_name: str) -> Quote:
        # 数据源随 Quote 落缓存（展示层"来源"列依据）
        if quote.extra.get("source") != source_name:
            quote = quote.model_copy(update={"extra": {**quote.extra, "source": source_name}})
        ttl = self._cache_strategy.get_ttl(quote.type, quote.market)
        # 日净值一天只更新一次，不用盘中短 TTL（避免反复请求净值源）
        if quote.data_kind is DataKind.DAILY_NAV and ttl < 3600:
            ttl = 3600
        cache_key = f"quote:{quote.code}"
        await self._cache.async_set(cache_key, self._quote_to_dict(quote), ttl)
        logger.info(
            "Quote fetched",
            context=LogContext(
                operation="fetch_quote",
                code=quote.code,
                market=quote.market.value,
                source=source_name,
                cache_hit=False,
            ),
        )
        return quote

    def _quote_to_dict(self, quote: Quote) -> dict:
        """将 Quote 对象转换为字典用于缓存。"""
        return {
            "code": quote.code,
            "name": quote.name,
            "price": quote.price,
            "change_percent": quote.change_percent,
            "update_time": quote.update_time.isoformat()
            if isinstance(quote.update_time, datetime)
            else quote.update_time,
            "market": quote.market.value if hasattr(quote.market, "value") else quote.market,
            "type": quote.type.value if hasattr(quote.type, "value") else quote.type,
            "data_kind": quote.data_kind.value if hasattr(quote.data_kind, "value") else quote.data_kind,
            "high": quote.high,
            "low": quote.low,
            "volume": quote.volume,
            "extra": dict(quote.extra) if quote.extra else {},
        }


# ── SourceRegistry（原 services/quote_registry.py）──


class SourceRegistry:
    """行情源注册表。

    sources 注册序仅作兜底排序；candidates 的顺序以 priority（配置
    quote_priority）为准，未列入 priority 的源排在链尾（按注册序）。
    """

    def __init__(self, sources: list[QuoteSourceABC], priority: list[str]):
        self._sources = list(sources)
        self._priority = list(priority)

    def _ordered(self) -> list[QuoteSourceABC]:
        rank = {name: i for i, name in enumerate(self._priority)}
        return sorted(self._sources, key=lambda s: (rank.get(s.name, len(rank)),))

    async def candidates(self, asset: Asset) -> list[QuoteSourceABC]:
        """返回受理该资产的源链（有序）。supports 抛异常视为不受理并留痕。"""
        chain = []
        for source in self._ordered():
            try:
                if await source.supports(asset):
                    chain.append(source)
            except Exception as e:  # R12：不静默吞
                logger.warning(f"supports() failed for source={source.name} asset={asset.code}: {e}")
        return chain


# ── 模块级单例（替代原 DI 容器装配）──
_settings = Settings()
quote_service = QuoteService(
    cache=FileCache(),
    config=_settings,
    http_client=http_client,
    cache_strategy=AssetTypeCacheStrategy.from_config(_settings),
    registry=SourceRegistry(
        sources=[
            EastmoneyQuoteSource(http_client=http_client),
            SinaQuoteSource(http_client=http_client),
            Etf88EstimateSource(http_client=http_client),
            FundNavQuoteSource(http_client=http_client),
        ],
        priority=_settings.quote_priority,
    ),
)
