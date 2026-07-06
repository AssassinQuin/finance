"""Gold reserve and central bank models."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from ...utils.time_util import MONTH_FORMAT


class GoldReserve(BaseModel):
    """Gold reserve data model for database operations."""

    model_config = ConfigDict(from_attributes=True)

    id: int | None = None
    country_code: str = ""
    country_name: str = ""
    amount_tonnes: float = 0.0
    report_date: date | None = None
    data_source: str = ""
    fetch_time: datetime | None = None

    @classmethod
    def from_monthly(
        cls, date_str: str, tonnes: float, country_code: str, country_name: str, source: str
    ) -> GoldReserve:
        dt = datetime.strptime(date_str, MONTH_FORMAT).date()
        return cls(
            country_code=country_code,
            country_name=country_name,
            amount_tonnes=round(tonnes, 2),
            report_date=dt,
            data_source=source,
            fetch_time=datetime.now(),
        )


class ChangeValue(BaseModel):
    """单区间变动值。"""

    absolute: float = Field(description="绝对变动（吨）")
    percent: float = Field(description="百分比变动（0.005 表示 0.5%）")


class CountryChange(BaseModel):
    """国家黄金储备变动汇总行。"""

    country_code: str = Field(description="ISO 国家代码")
    country_name: str = Field(description="国家/组织中文名")
    current_amount: float = Field(description="当前储备量（吨）")
    current_date: str = Field(description="当前数据月份 YYYY-MM")
    change_1m: ChangeValue | None = Field(default=None, description="1月变动；None=数据不足")
    change_3m: ChangeValue | None = Field(default=None, description="3月变动；None=数据不足")
    change_6m: ChangeValue | None = Field(default=None, description="6月变动；None=数据不足")
    change_12m: ChangeValue | None = Field(default=None, description="12月变动；None=数据不足")
