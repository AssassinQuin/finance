"""Store classes for data access layer."""

from .asset_price_history import AssetPriceHistoryStore
from .etf_premium import ETFPremiumStore

__all__ = [
    "AssetPriceHistoryStore",
    "ETFPremiumStore",
]
