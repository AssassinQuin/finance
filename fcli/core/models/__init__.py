"""Models package - unified data models."""

from .asset import Asset, ExchangeRate, Quote
from .asset_master import AssetMaster
from .base import AssetType, Market
from .fund import Fund, FundSearchResult, FundType, InvestType
from .gold import GoldReserve
from .gold_supply_demand import GoldSupplyDemand
from .gpr import GPR_COUNTRY_NAMES, GPRHistory, GPRIndexType

__all__ = [
    # Base types
    "Market",
    "AssetType",
    # Asset models
    "Asset",
    "Quote",
    "ExchangeRate",
    "AssetMaster",
    # Fund models
    "Fund",
    "FundSearchResult",
    "FundType",
    "InvestType",
    # Gold models
    "GoldReserve",
    "GoldSupplyDemand",
    # GPR models
    "GPRHistory",
    "GPRIndexType",
    "GPR_COUNTRY_NAMES",
]
