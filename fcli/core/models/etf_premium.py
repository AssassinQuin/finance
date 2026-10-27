"""ETF premium/discount history models."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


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
