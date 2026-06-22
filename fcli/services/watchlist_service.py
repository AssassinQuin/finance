"""Watchlist service for managing user's tracked assets."""

from ..core.code_mapper import code_mapper
from ..core.interfaces.source import QuoteSourceABC
from ..core.interfaces.storage import StorageABC
from ..core.models import Asset, AssetType
from ..core.storage import FileStorage
from ..utils.logger import get_logger

logger = get_logger("fcli.watchlist")


class WatchlistService:
    def __init__(
        self,
        storage: StorageABC | None = None,
        fund_probe: QuoteSourceABC | None = None,
    ):
        self._storage = storage or FileStorage()
        self._fund_probe = fund_probe

    async def list_assets(self) -> list[Asset]:
        return await self._storage.load()

    async def add_assets(self, codes: list[str]) -> int:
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
        """对 0 开头歧义代码调用基金探针验证：命中则改判为 FUND 并更新 name。
        探针不可用或返回空时保持原识别，不阻断 add 流程。"""
        if not self._fund_probe:
            return asset
        if asset.type != AssetType.STOCK:
            return asset
        if not code_mapper.is_fund_ambiguous(asset.code):
            return asset

        try:
            quote = await self._fund_probe.fetch_single(asset)
        except Exception as e:
            logger.warning(f"Fund probe failed for {asset.code}: {e}")
            return asset

        if quote is None:
            return asset

        return asset.model_copy(update={"type": AssetType.FUND, "name": quote.name})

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
