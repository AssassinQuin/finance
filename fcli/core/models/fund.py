"""Fund type enums (V5: 基金数据统一入 assets 表，Fund/FundSearchResult 模型已删)."""

from enum import Enum


class FundType(str, Enum):
    """Fund type enumeration（存 assets.extra.fund_type）."""

    INDEX = "INDEX"
    ETF = "ETF"
    FUND = "FUND"


class InvestType(str, Enum):
    """Investment type enumeration（存 assets.extra.invest_type）."""

    PASSIVE = "被动指数型"
    ENHANCED = "增强指数型"
    ACTIVE = "主动管理型"
