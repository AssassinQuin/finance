"""FCLI 全部数据模型（v6 单文件）。

Asset/Quote 的 api_code/market 字段是持久化事实（watchlist.json）与
sina 请求键（sh600519 形态），经消费面核实保留，不做瘦身。
"""

from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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


class Asset(BaseModel):
    """User's watchlist asset."""

    code: str = Field(..., description="User facing code, e.g., SP500, 000218")
    api_code: str = Field(..., description="API parameter, e.g., gb_$spx")
    name: str
    market: Market
    type: AssetType
    added_at: datetime = Field(default_factory=datetime.now)
    extra: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="ignore")  # 容忍旧 watchlist.json 的多余字段


class Quote(BaseModel):
    """Real-time quote data."""

    code: str
    name: str
    price: float
    change_percent: float
    update_time: datetime  # 使用 datetime 类型，在展示层格式化
    market: Market
    type: AssetType
    data_kind: DataKind = DataKind.REALTIME
    currency: str | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class ETFPremiumHistory(BaseModel):
    """ETF daily premium/discount history.

    premium_rate is a percentage: (close_price / nav - 1) * 100.
    Positive values are premiums; negative values are discounts.
    """

    model_config = ConfigDict(from_attributes=True)

    etf_code: str = Field(..., description="ETF code, e.g. 159659")
    etf_name: str = Field(..., description="ETF name")
    trade_date: date = Field(..., description="CN trading date")
    close_price: float = Field(..., description="ETF close price")
    nav: float = Field(..., gt=0, description="Fund net asset value on the same date")
    premium_rate: float = Field(..., description="Premium/discount rate in percent")
    fetched_at: datetime | None = None


class AssetPricePoint(BaseModel):
    """单资产单日价格点（nav=场外净值 / close=场内收盘或盘中快照）."""

    model_config = ConfigDict(from_attributes=True)

    code: str = Field(..., description="资产代码")
    trade_date: date = Field(..., description="交易日")
    price: float = Field(..., gt=0, description="净值或收盘价")
    data_kind: str = Field(..., description="nav / close")
    source: str = Field(default="", description="pingzhongdata / eastmoney / tencent / quote")
    fetched_at: datetime | None = None


__all__ = [
    "Market",
    "AssetType",
    "DataKind",
    "Asset",
    "Quote",
    "ETFPremiumHistory",
    "AssetPricePoint",
]
