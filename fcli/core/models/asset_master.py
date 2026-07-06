"""Asset master model —— 统一资产搜索宇宙（STOCK / FUND / INDEX）。

asset_master 表是 watchlist add 模糊搜索的 source-of-truth：
- STOCK：A股 / 港股 / 美股个股（akshare 全量刷新）
- FUND：funds 表的镜像行（mirror_funds 同步，仅作搜索索引）
- INDEX：市场指数（沪深300 / HSI / .DJI 等）

详见 .claude/coder-state/specs-active/20260702-112113-asset-unified-search/。
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from .base import AssetType, Market


class AssetMaster(BaseModel):
    """资产搜索宇宙中的单条记录。

    主键为 (code, market, asset_type) 三元组：
    - 600519 + CN + STOCK = 贵州茅台
    - 510300 + CN + FUND  = 沪深300ETF
    - 000300 + CN + INDEX = 沪深300指数
    同 code 跨 type / 跨 market 不会冲突。
    """

    code: str = Field(..., description="资产代码（600519 / 000300 / AAPL）")
    name: str = Field(..., description="资产名称（贵州茅台 / 沪深300 / Apple Inc）")
    asset_type: AssetType = Field(
        ...,
        description="资产类型：STOCK / FUND / INDEX（FUND 为 funds 表镜像，仅作搜索索引）",
    )
    market: Market = Field(..., description="市场：CN / HK / US / GLOBAL")

    extra: dict[str, Any] = Field(
        default_factory=dict,
        description="扩展字段（industry / listing_date / pinyin / cn_spell 等）",
    )

    source: str = Field(
        ...,
        description="数据来源（akshare / eastmoney / funds-mirror）",
    )
    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        description="本条记录的最后更新时间（UTC）",
    )
