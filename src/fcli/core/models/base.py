"""Base enums and types shared across models."""

from enum import Enum


class Market(str, Enum):
    """Market/region enumeration."""

    CN = "CN"
    HK = "HK"
    US = "US"
    GLOBAL = "GLOBAL"


class AssetType(str, Enum):
    """Asset type enumeration."""

    STOCK = "STOCK"
    FUND = "FUND"
    INDEX = "INDEX"
    FOREX = "FOREX"
    BOND = "BOND"
    GOLD = "GOLD"


class DataKind(str, Enum):
    """行情数据种类（估值≠净值）。"""

    REALTIME = "realtime"  # 场内实时行情
    ESTIMATE = "estimate"  # 盘中估算估值（带溯源元数据）
    DAILY_NAV = "daily_nav"  # 日净值（非实时）


SOURCE_PBOC = "PBOC"
SOURCE_SAFE = "SAFE"
SOURCE_IMF = "IMF"
SOURCE_AKSHARE = "Akshare"
SOURCE_FRANKFURTER = "Frankfurter"
SOURCE_WGC = "WGC"

COUNTRY_CN_CODE = "CHN"
COUNTRY_CN_NAME = "中国"
