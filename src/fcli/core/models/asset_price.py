"""自选资产历史价格/净值模型."""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class AssetPricePoint(BaseModel):
    """单资产单日价格点（nav=场外净值 / close=场内收盘或盘中快照）."""

    model_config = ConfigDict(from_attributes=True)

    code: str = Field(..., description="资产代码")
    trade_date: date = Field(..., description="交易日")
    price: float = Field(..., gt=0, description="净值或收盘价")
    data_kind: str = Field(..., description="nav / close")
    source: str = Field(default="", description="pingzhongdata / eastmoney / tencent / quote")
    fetched_at: datetime | None = None
