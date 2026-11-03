"""缓存策略：按资产类型 × 交易时段的动态 TTL（v6 平铺配置）。"""

from abc import ABC, abstractmethod
from datetime import datetime

from .models.base import AssetType, Market


class CacheStrategyBase(ABC):
    """缓存策略抽象基类."""

    @abstractmethod
    def get_ttl(self, asset_type: AssetType, market: Market | None = None, check_time: datetime | None = None) -> int:
        """获取缓存TTL（秒）"""


class AssetTypeCacheStrategy(CacheStrategyBase):
    """STOCK/FUND/INDEX 区分交易时段；其余类型（v6 后不再出现）走 default_ttl。"""

    def __init__(
        self,
        stock_trading_ttl: int = 30,
        stock_non_trading_ttl: int = 300,
        fund_trading_ttl: int = 60,
        fund_non_trading_ttl: int = 300,
        index_trading_ttl: int = 30,
        index_non_trading_ttl: int = 300,
        default_ttl: int = 3600,
    ):
        self._ttls: dict[AssetType, dict[str, int]] = {
            AssetType.STOCK: {"trading": stock_trading_ttl, "non_trading": stock_non_trading_ttl},
            AssetType.FUND: {"trading": fund_trading_ttl, "non_trading": fund_non_trading_ttl},
            AssetType.INDEX: {"trading": index_trading_ttl, "non_trading": index_non_trading_ttl},
        }
        self._default_ttl = default_ttl

    def get_ttl(self, asset_type: AssetType, market: Market | None = None, check_time: datetime | None = None) -> int:
        ttl_config = self._ttls.get(asset_type)
        if ttl_config is None:
            return self._default_ttl
        if market is not None:
            from ..utils.time_util import is_trading_hours, now_for_market

            if check_time is None:
                check_time = now_for_market(market)
            in_trading = is_trading_hours(market, check_time)
            return ttl_config["trading"] if in_trading else ttl_config["non_trading"]
        return ttl_config["trading"]

    @classmethod
    def from_config(cls, config) -> "AssetTypeCacheStrategy":
        """从平铺 Settings 创建（字段同名直读）。"""
        return cls(
            stock_trading_ttl=config.stock_trading_ttl,
            stock_non_trading_ttl=config.stock_non_trading_ttl,
            fund_trading_ttl=config.fund_trading_ttl,
            fund_non_trading_ttl=config.fund_non_trading_ttl,
            index_trading_ttl=config.index_trading_ttl,
            index_non_trading_ttl=config.index_non_trading_ttl,
            default_ttl=config.default_ttl,
        )
