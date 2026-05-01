"""Logging and system models."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .base import AssetType, Market


class WatchlistAssetDB(BaseModel):
    """Watchlist asset database model."""

    model_config = ConfigDict(from_attributes=True)

    code: str = ""
    name: str = ""
    market: Market = Market.CN
    type: AssetType = AssetType.STOCK
    extra: dict[str, Any] = Field(default_factory=dict)
    added_at: datetime | None = None
