"""Cache implementations - File-based with TTL support + 按类型 TTL 策略."""

import asyncio
import json
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from fcli.config import config
from fcli.logger import get_logger
from fcli.models import AssetType, Market


class CacheABC:
    """缓存接口（原 core/interfaces/cache.py；v6 内联）。"""

    def get(self, key: str) -> "dict[str, Any] | None": ...
    def set(self, key: str, data: dict, ttl: int = 300) -> None: ...
    def delete(self, key: str) -> None: ...
    def clear(self) -> None: ...
    async def async_get(self, key: str) -> "dict[str, Any] | None": ...
    async def async_set(self, key: str, data: dict, ttl: int = 300) -> None: ...
    async def async_delete(self, key: str) -> None: ...


logger = get_logger("fcli.cache")


class FileCache(CacheABC):
    def __init__(self):
        self.file_path = config.data_dir / "cache.json"
        self._ensure_file()
        self._cache: dict[str, Any] = self._load()

    def _ensure_file(self):
        if not self.file_path.exists():
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.file_path, "w") as f:
                json.dump({}, f)

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.file_path) as f:
                loaded: dict[str, Any] = json.load(f)
                return loaded
        except (json.JSONDecodeError, FileNotFoundError):
            return {}

    def _save(self):
        with open(self.file_path, "w") as f:
            json.dump(self._cache, f, indent=2, ensure_ascii=False)

    async def _async_save(self):
        try:
            await asyncio.to_thread(self._save)
        except Exception as e:
            logger.error(f"Async save failed: {e}")

    def get(self, key: str) -> Any | None:
        if key in self._cache:
            entry = self._cache[key]
            if entry["expire_at"] > time.time():
                return entry["data"]
            else:
                del self._cache[key]
        return None

    def set(self, key: str, data: dict, ttl: int = 300) -> None:
        self._cache[key] = {"data": data, "expire_at": time.time() + ttl}

    def delete(self, key: str):
        if key in self._cache:
            del self._cache[key]

    def clear(self):
        self._cache = {}

    async def async_get(self, key: str) -> Any | None:
        return self.get(key)

    async def async_set(self, key: str, data: dict, ttl: int = 300) -> None:
        self.set(key, data, ttl)
        await self._async_save()

    async def async_delete(self, key: str):
        self.delete(key)
        await self._async_save()

    async def async_clear(self):
        self.clear()
        await self._async_save()


# ── 缓存策略（原 core/cache_strategy.py）──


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
            from fcli.times import is_trading_hours, now_for_market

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


# ── 模块级单例 ──
file_cache = FileCache()
