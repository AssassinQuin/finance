"""Watchlist service for managing user's tracked assets."""

from __future__ import annotations

from ..core.code_mapper import code_mapper
from ..core.interfaces.source import QuoteSourceABC
from ..core.interfaces.storage import StorageABC
from ..core.models import Asset, AssetType
from ..core.storage import FileStorage
from ..utils.logger import get_logger

logger = get_logger("fcli.watchlist")


class WatchlistService:
    """自选股管理服务。

    - ``add_assets(codes)`` —— 精确代码入口（v6 起唯一入口；名称搜索链已移除）。
      歧义代码（0 开头）经 fund_probe 探针验证 type；探针不可用时不阻断。
    """

    def __init__(
        self,
        storage: StorageABC | None = None,
        fund_probe: QuoteSourceABC | None = None,
    ):
        self._storage: StorageABC = storage or FileStorage()
        self._fund_probe = fund_probe

    async def list_assets(self) -> list[Asset]:
        return await self._storage.load()

    async def add_assets(self, codes: list[str]) -> int:
        """按精确代码批量添加（探针补全基金 type/name；name 未解析时以 code 入列，
        首次查行情时由行情源带回真实名称）。"""
        if not codes:
            return 0

        added = 0
        for code in codes:
            asset = code_mapper.create_asset(code)
            asset = await self._resolve_type(asset)
            if await self._storage.add(asset):
                added += 1
        return added

    async def _resolve_type(self, asset: Asset) -> Asset:
        """基金代码补全：歧义代码（0 开头）探针验证 type；明确基金代码（159xxx 等）
        name 仍为 code 时探针补全 name。探针不可用或返回空时不阻断 add 流程。"""
        if not self._fund_probe:
            return asset

        # 歧义代码：既可能是股票也可能是基金，探针验证并改判 type + 补全 name
        if asset.type == AssetType.STOCK and code_mapper.is_fund_ambiguous(asset.code):
            return await self._probe_and_resolve(asset, flip_to_fund=True)

        # 明确基金代码：name 仍为 code 时探针补全 name（净值源对部分品种可能无数据，失败时保留 code）
        if asset.type == AssetType.FUND and asset.name == asset.code:
            return await self._probe_and_resolve(asset, flip_to_fund=False)

        return asset

    async def _probe_and_resolve(self, asset: Asset, flip_to_fund: bool) -> Asset:
        """调用 fund_probe 探针；flip_to_fund=True 时把 STOCK 改判为 FUND。"""
        probe = self._fund_probe
        assert probe is not None  # 调用方已检查 fund_probe 可用性

        try:
            quote = await probe.fetch_single(asset)
        except Exception as e:
            logger.warning(f"Fund probe failed for {asset.code}: {e}")
            return asset

        if quote is None:
            return asset

        update: dict[str, str | AssetType] = {"name": quote.name}
        if flip_to_fund:
            update["type"] = AssetType.FUND
        return asset.model_copy(update=update)

    async def remove_asset(self, code: str) -> bool:
        """Remove asset from watchlist. Returns True if removed."""
        return await self._storage.remove(code.upper())

    async def remove_assets(self, codes: list[str]) -> int:
        """Remove multiple assets from watchlist. Returns count removed."""
        if not codes:
            return 0
        removed = 0
        for code in codes:
            if await self._storage.remove(code.upper()):
                removed += 1
        return removed

    async def clear_all(self) -> int:
        """Clear all assets from watchlist. Returns count cleared."""
        return await self._storage.clear()
