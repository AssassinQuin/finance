"""Store classes for data access layer."""

from .base import BaseStore
from .exchange_rate import ExchangeRateStore
from .fund import FundStore
from .gold import GoldReserveStore, GoldStore
from .gold_supply_demand import GoldSupplyDemandStore
from .gpr import GPRHistoryStore
from .watchlist import WatchlistAssetStore

__all__ = [
    "BaseStore",
    "ExchangeRateStore",
    "FundStore",
    "GoldReserveStore",
    "GoldStore",
    "GoldSupplyDemandStore",
    "GPRHistoryStore",
    "WatchlistAssetStore",
]
