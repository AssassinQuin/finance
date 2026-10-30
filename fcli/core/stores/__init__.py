"""Store classes for data access layer."""

from .asset import AssetsStore
from .base import BaseStore
from .etf_premium import ETFPremiumStore
from .gold import GoldReserveStore, GoldStore
from .gold_supply_demand import GoldSupplyDemandStore

__all__ = [
    "AssetsStore",
    "BaseStore",
    "ETFPremiumStore",
    "GoldReserveStore",
    "GoldStore",
    "GoldSupplyDemandStore",
]
