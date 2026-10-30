"""Gold reserve and central bank models."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from ...utils.time_util import MONTH_FORMAT

# ---------------------------------------------------------------------------
# 央行黄金储备国家代码 → 中文名映射（V5 起唯一权威来源）
# 覆盖所有写入路径（IMF 批量 46 键 + CHN/RUS 专项）；未命中回退显示 code。
# ---------------------------------------------------------------------------
GOLD_COUNTRY_CODES: dict[str, str] = {
    "USA": "美国",
    "DEU": "德国",
    "IMF": "国际货币基金组织",
    "ITA": "意大利",
    "FRA": "法国",
    "RUS": "俄罗斯",
    "CHN": "中国",
    "CHE": "瑞士",
    "JPN": "日本",
    "IND": "印度",
    "TUR": "土耳其",
    "NLD": "荷兰",
    "SAU": "沙特阿拉伯",
    "GBR": "英国",
    "LBN": "黎巴嫩",
    "KAZ": "哈萨克斯坦",
    "PRT": "葡萄牙",
    "UZB": "乌兹别克斯坦",
    "AUT": "奥地利",
    "SGP": "新加坡",
    "KOR": "韩国",
    "BRA": "巴西",
    "BEL": "比利时",
    "ARG": "阿根廷",
    "THA": "泰国",
    "VEN": "委内瑞拉",
    "MEX": "墨西哥",
    "SWE": "瑞典",
    "POL": "波兰",
    "AUS": "澳大利亚",
    "PHL": "菲律宾",
    "IDN": "印度尼西亚",
    "MYS": "马来西亚",
    "CAN": "加拿大",
    "ESP": "西班牙",
    "FIN": "芬兰",
    "NOR": "挪威",
    "DNK": "丹麦",
    "CZE": "捷克",
    "HUN": "匈牙利",
    "ROU": "罗马尼亚",
    "GRC": "希腊",
    "ISR": "以色列",
    "EGY": "埃及",
    "ZAF": "南非",
    "NGA": "尼日利亚",
    "VNM": "越南",
}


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
