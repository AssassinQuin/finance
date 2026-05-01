"""Fund market data models."""

from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from .base import Market


class FundType(str, Enum):
    """Fund type enumeration."""

    INDEX = "INDEX"
    ETF = "ETF"
    FUND = "FUND"


class InvestType(str, Enum):
    """Investment type enumeration."""

    PASSIVE = "被动指数型"
    ENHANCED = "增强指数型"
    ACTIVE = "主动管理型"


class Fund(BaseModel):
    """Fund basic information with optional latest scale."""

    code: str = Field(..., description="Fund code (基金代码)")
    name: str = Field(..., description="Full fund name (基金全称)")
    fund_type: FundType = Field(..., description="Fund type: INDEX, ETF, FUND")
    market: Market = Field(default=Market.CN, description="Market: CN, HK, US")
    invest_type: InvestType | None = Field(None, description="Investment type")

    management_fee: float | None = Field(None, description="Annual management fee rate")
    custody_fee: float | None = Field(None, description="Annual custody fee rate")

    fund_company: str | None = Field(None, description="Fund company")

    scale: float | None = Field(None, description="Current scale in 100M yuan (规模-亿元)")
    share: float | None = Field(None, description="Shares in 100M (份额-亿份)")
    nav: float | None = Field(None, description="Net asset value (单位净值)")
    scale_date: date | None = Field(None, description="Scale data date")

    extra: dict[str, Any] = Field(default_factory=dict)

    @property
    def name_short(self) -> str | None:
        return self.extra.get("name_short")

    @property
    def tracking_index(self) -> str | None:
        return self.extra.get("tracking_index")

    @property
    def inception_date(self) -> date | None:
        return self.extra.get("inception_date")

    @property
    def listing_date(self) -> date | None:
        return self.extra.get("listing_date")


class FundSearchResult(BaseModel):
    """Fund search result with relevance score."""

    fund: Fund
    relevance: float = Field(..., description="Search relevance score (0-1)")
    matched_field: str = Field(..., description="Which field matched: code, name, name_short")
