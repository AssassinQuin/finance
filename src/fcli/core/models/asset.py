"""Asset and Quote models."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from .base import AssetType, DataKind, Market


class Asset(BaseModel):
    """User's watchlist asset."""

    code: str = Field(..., description="User facing code, e.g., SP500, 000218")
    api_code: str = Field(..., description="API parameter, e.g., gb_$spx")
    name: str
    market: Market
    type: AssetType
    added_at: datetime = Field(default_factory=datetime.now)
    extra: dict[str, Any] = Field(default_factory=dict)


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
