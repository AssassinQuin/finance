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
    from ..core.stores.asset_master import AssetMasterStore
    from ..services.asset_search_service import AssetSearchService
    from ..services.etf_premium_service import ETFPremiumService
    from ..services.fcpi_service import FCPIService
    from ..services.forex_service import ForexService
    from ..services.fund_service import FundService
    from ..services.gold_reserve_service import GoldReserveService
    from ..services.gold_supply_demand_service import GoldSupplyDemandService
    from ..services.gpr_service import GPRService
    from ..services.quote_service import QuoteService
    from ..services.scrapers.akshare_scraper import AkShareScraper
    from ..services.scrapers.eastmoney_suggest_source import EastmoneySuggestSource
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
        self._gold_reserve_service: GoldReserveService | None = None
        self._gold_supply_demand_service: GoldSupplyDemandService | None = None
        self._forex_service: ForexService | None = None
        self._gpr_service: GPRService | None = None
        self._fcpi_service: FCPIService | None = None
        self._etf_premium_service: ETFPremiumService | None = None
        self._fund_service: FundService | None = None
        self._watchlist_service: WatchlistService | None = None
        self._asset_master_store: AssetMasterStore | None = None
        self._akshare_scraper: AkShareScraper | None = None
        self._eastmoney_suggest_source: EastmoneySuggestSource | None = None
        self._asset_search_service: AssetSearchService | None = None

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
            from ..services.quote_service import QuoteService
            from ..services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource
            from ..services.scrapers.sina_quote_source import SinaQuoteSource

            sina_source = SinaQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
            eastmoney_source = EastmoneyQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
            fund_source = FundNavQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
            self._quote_service = QuoteService(
                cache=self.cache,
                config=self._config,
                http_client=self.http_client,
                cache_strategy=self.cache_strategy,
                sources=[sina_source, eastmoney_source],
                fund_source=fund_source,
            )
        return self._quote_service

    @property
    def gold_reserve_service(self) -> GoldReserveService:
        if self._gold_reserve_service is None:
            from ..core.stores.gold import GoldReserveStore
            from ..services.gold_reserve_service import GoldReserveService
            from ..services.scrapers.akshare_scraper import AkShareScraper
            from ..services.scrapers.imf_scraper import IMFScraper
            from ..services.scrapers.ria_scraper import RIAScraper

            self._gold_reserve_service = GoldReserveService(
                gold_reserve_store=GoldReserveStore(),
                imf_scraper=IMFScraper(
                    http_client=self.http_client,
                    settings=self._config,
                ),
                cache=self.cache,
                cache_strategy=self.cache_strategy,
                akshare_scraper=AkShareScraper(),
                ria_scraper=RIAScraper(http_client=self.http_client),
            )
        return self._gold_reserve_service

    @property
    def gold_supply_demand_service(self) -> GoldSupplyDemandService:
        if self._gold_supply_demand_service is None:
            from ..core.stores.gold_supply_demand import GoldSupplyDemandStore
            from ..services.gold_supply_demand_service import GoldSupplyDemandService
            from ..services.scrapers.wgc_scraper import WGCScraper

            self._gold_supply_demand_service = GoldSupplyDemandService(
                wgc_scraper=WGCScraper(
                    http_client=self.http_client,
                ),
                gold_supply_demand_store=GoldSupplyDemandStore(),
            )
        return self._gold_supply_demand_service

    @property
    def forex_service(self) -> ForexService:
        if self._forex_service is None:
            from ..core.stores.exchange_rate import ExchangeRateStore
            from ..services.forex_service import ForexService
            from ..services.scrapers.exchangerate_source import ExchangeRateSource
            from ..services.scrapers.frankfurter_source import FrankfurterSource

            sources = [
                FrankfurterSource(http_client=self.http_client, config=self._config),
                ExchangeRateSource(http_client=self.http_client, config=self._config),
            ]
            self._forex_service = ForexService(
                sources=sources,
                exchange_rate_store=ExchangeRateStore(),
                cache_backend=self.cache,
                settings=self._config,
                client=self.http_client,
            )
        return self._forex_service

    @property
    def gpr_service(self) -> GPRService:
        if self._gpr_service is None:
            from ..core.stores.gpr import GPRHistoryStore
            from ..services.gpr_service import GPRService
            from ..services.scrapers.gpr_scraper import GPRScraper

            self._gpr_service = GPRService(
                gpr_history_store=GPRHistoryStore(),
                settings=self._config,
                gpr_scraper=GPRScraper(),
            )
        return self._gpr_service

    @property
    def fcpi_service(self) -> FCPIService:
        if self._fcpi_service is None:
            from ..core.stores.fcpi import FCPIHistoryStore
            from ..services.fcpi_service import FCPIService
            from ..services.scrapers.fcpi_scraper import FCPIScraper

            self._fcpi_service = FCPIService(
                fcpi_history_store=FCPIHistoryStore(),
                settings=self._config,
                fcpi_scraper=FCPIScraper(),
            )
        return self._fcpi_service

    @property
    def etf_premium_service(self) -> ETFPremiumService:
        if self._etf_premium_service is None:
            from ..core.stores.etf_premium import ETFPremiumStore
            from ..services.etf_premium_service import ETFPremiumService
            from ..services.scrapers.etf_premium_scraper import ETFPremiumScraper
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource

            fund_nav_source = FundNavQuoteSource(
                http_client=self.http_client,
                config=self._config,
            )
            self._etf_premium_service = ETFPremiumService(
                store=ETFPremiumStore(),
                scraper=ETFPremiumScraper(
                    http_client=self.http_client,
                    fund_nav_source=fund_nav_source,
                ),
            )
        return self._etf_premium_service

    @property
    def fund_service(self) -> FundService:
        if self._fund_service is None:
            from ..core.stores.fund import FundStore
            from ..services.fund_service import FundService
            from ..services.scrapers.fund_scraper import FundScraper

            self._fund_service = FundService(
                fund_store=FundStore(),
                fund_scraper=FundScraper(),
            )
        return self._fund_service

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
                asset_search_service=self.asset_search_service,
            )
        return self._watchlist_service

    @property
    def asset_master_store(self) -> AssetMasterStore:
        if self._asset_master_store is None:
            from ..core.stores.asset_master import AssetMasterStore

            self._asset_master_store = AssetMasterStore()
        return self._asset_master_store

    @property
    def akshare_scraper(self) -> AkShareScraper:
        """共享的 AkShareScraper 实例（gold_reserve_service 内部另自建一份，互不干扰）。

        asset_search_service.refresh_master 通过它调用 scrape_cn_stocks 等方法
        （方法由 S2 扩展到 AkShareScraper 上）。
        """
        if self._akshare_scraper is None:
            from ..services.scrapers.akshare_scraper import AkShareScraper

            self._akshare_scraper = AkShareScraper()
        return self._akshare_scraper

    @property
    def eastmoney_suggest_source(self) -> EastmoneySuggestSource:
        if self._eastmoney_suggest_source is None:
            from ..services.scrapers.eastmoney_suggest_source import EastmoneySuggestSource

            self._eastmoney_suggest_source = EastmoneySuggestSource(http_client=self.http_client)
        return self._eastmoney_suggest_source

    @property
    def asset_search_service(self) -> AssetSearchService:
        if self._asset_search_service is None:
            from ..services.asset_search_service import AssetSearchService

            self._asset_search_service = AssetSearchService(
                asset_master_store=self.asset_master_store,
                akshare_scraper=self.akshare_scraper,
                suggest_source=self.eastmoney_suggest_source,
            )
        return self._asset_search_service

    @asynccontextmanager
    async def session(self):
        from .database import Database

        async with Database.session(self._config):
            yield


container = Container()
