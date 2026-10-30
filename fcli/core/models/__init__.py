"""Models package - unified data models."""

from .asset import Asset, ExchangeRate, Quote
from .asset_master import AssetMaster
from .base import AssetType, Market
from .etf_premium import ETFPremiumHistory
from .fund import FundType, InvestType
from .gold import GOLD_COUNTRY_CODES, GoldReserve
from .gold_supply_demand import GoldSupplyDemand

__all__ = [
    # Base types
    "Market",
    "AssetType",
    # Asset models
    "Asset",
    "Quote",
    "ExchangeRate",
    "AssetMaster",
    "ETFPremiumHistory",
    # Fund enums（基金细分存 AssetMaster.extra）
    "FundType",
    "InvestType",
    # Gold models
    "GoldReserve",
    "GoldSupplyDemand",
    "GOLD_COUNTRY_CODES",
]
