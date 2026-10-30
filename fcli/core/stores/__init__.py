"""Store classes for data access layer."""

from .asset import AssetsStore
from .asset_price_history import AssetPriceHistoryStore
from .base import BaseStore
from .etf_premium import ETFPremiumStore
from .gold import GoldReserveStore, GoldStore
from .gold_supply_demand import GoldSupplyDemandStore

__all__ = [
    "AssetsStore",
    "AssetPriceHistoryStore",
    "BaseStore",
    "ETFPremiumStore",
    "GoldReserveStore",
    "GoldStore",
    "GoldSupplyDemandStore",
]
