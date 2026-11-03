"""Dependency injection container.

Centralized management of all service dependencies for decoupling and testability.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from ..infra.http_client import HttpClient, http_client
from .cache import FileCache
from .cache_strategy import AssetTypeCacheStrategy, CacheStrategyBase
from .config import Settings, config
from .interfaces.cache import CacheABC
from .interfaces.storage import StorageABC
from .storage import FileStorage

if TYPE_CHECKING:
    from ..services.asset_history_service import AssetHistoryService
    from ..services.etf_premium_service import ETFPremiumService
    from ..services.quote_service import QuoteService
    from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource
    from ..services.watchlist_service import WatchlistService


class Container:
    """Dependency injection container.

    Manages all service instances with:
    - Lazy initialization
    - Singleton pattern
    - Replaceable dependencies (for testing)
    """

    def __init__(self, settings: Settings | None = None):
        self._config = settings or config

        self._cache: CacheABC | None = None
        self._storage: StorageABC | None = None
        self._http_client: HttpClient | None = None
        self._cache_strategy: CacheStrategyBase | None = None
        self._quote_service: QuoteService | None = None
        self._etf_premium_service: ETFPremiumService | None = None
        self._watchlist_service: WatchlistService | None = None
        self._fund_nav_source: FundNavQuoteSource | None = None
        self._asset_history_service: AssetHistoryService | None = None

    @property
    def config(self) -> Settings:
        return self._config

    @property
    def cache(self) -> CacheABC:
        if self._cache is None:
            self._cache = FileCache()
        return self._cache

    @property
    def storage(self) -> StorageABC:
        if self._storage is None:
            self._storage = FileStorage()
        return self._storage

    @property
    def http_client(self) -> HttpClient:
        if self._http_client is None:
            self._http_client = http_client
        return self._http_client

    @property
    def cache_strategy(self) -> CacheStrategyBase:
        if self._cache_strategy is None:
            self._cache_strategy = AssetTypeCacheStrategy.from_config(self._config)
        return self._cache_strategy

    @property
    def quote_service(self) -> QuoteService:
        if self._quote_service is None:
            from ..services.quote_registry import SourceRegistry
            from ..services.quote_service import QuoteService
            from ..services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
            from ..services.scrapers.etf88_estimate_source import Etf88EstimateSource
            from ..services.scrapers.sina_quote_source import SinaQuoteSource

            fund_source = self.fund_nav_source
            registry = SourceRegistry(
                sources=[
                    EastmoneyQuoteSource(http_client=self.http_client, config=self._config),
                    SinaQuoteSource(http_client=self.http_client, config=self._config),
                    Etf88EstimateSource(http_client=self.http_client, config=self._config),
                    fund_source,
                ],
                priority=self._config.datasource.quote_priority,
            )
            self._quote_service = QuoteService(
                cache=self.cache,
                config=self._config,
                http_client=self.http_client,
                cache_strategy=self.cache_strategy,
                registry=registry,
            )
        return self._quote_service

    @property
    def etf_premium_service(self) -> ETFPremiumService:
        if self._etf_premium_service is None:
            from ..core.stores.etf_premium import ETFPremiumStore
            from ..services.etf_premium_service import ETFPremiumService
            from ..services.scrapers.etf_premium_scraper import ETFPremiumScraper

            # 复用 quote_service 链上的 fund_nav 实例（fetch_base_nav 依赖保全）
            self._etf_premium_service = ETFPremiumService(
                store=ETFPremiumStore(),
                scraper=ETFPremiumScraper(
                    http_client=self.http_client,
                    fund_nav_source=self.fund_nav_source,
                ),
            )
        return self._etf_premium_service

    @property
    def watchlist_service(self) -> WatchlistService:
        if self._watchlist_service is None:
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource
            from ..services.watchlist_service import WatchlistService

            fund_probe = FundNavQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
            self._watchlist_service = WatchlistService(
                storage=self.storage,
                fund_probe=fund_probe,
            )
        return self._watchlist_service

    @property
    def fund_nav_source(self) -> FundNavQuoteSource:
        """共享的基金净值源实例（quote_service 注册表与 etf_premium_service 共用）。"""
        if self._fund_nav_source is None:
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource

            self._fund_nav_source = FundNavQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
        return self._fund_nav_source

    @property
    def asset_history_service(self) -> AssetHistoryService:
        """自选资产历史序列记录器（复用共享 fund_nav 与折溢价 K 线双源）。"""
        if self._asset_history_service is None:
            from ..core.stores.asset_price_history import AssetPriceHistoryStore
            from ..services.asset_history_service import AssetHistoryService

            self._asset_history_service = AssetHistoryService(
                store=AssetPriceHistoryStore(),
                fund_nav_source=self.fund_nav_source,
                kline_scraper=self.etf_premium_service._scraper,
            )
        return self._asset_history_service

    @asynccontextmanager
    async def session(self):
        from .database import Database

        async with Database.session(self._config):
            yield


container = Container()
