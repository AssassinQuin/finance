"""Models package - unified data models."""

from .asset import Asset, ExchangeRate, Quote
from .asset_master import AssetMaster
from .asset_price import AssetPricePoint
from .base import AssetType, DataKind, Market
from .etf_premium import ETFPremiumHistory
from .fund import FundType, InvestType

__all__ = [
    # Base types
    "Market",
    "AssetType",
    "DataKind",
    # Asset models
    "Asset",
    "Quote",
    "ExchangeRate",
    "AssetMaster",
    "AssetPricePoint",
    "ETFPremiumHistory",
    # Fund enums（基金细分存 AssetMaster.extra）
    "FundType",
    "InvestType",
]
