"""Watchlist service for managing user's tracked assets."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.code_mapper import code_mapper
from ..core.exceptions import AssetNotFoundError, ErrorCode
from ..core.interfaces.source import QuoteSourceABC
from ..core.interfaces.storage import StorageABC
from ..core.models import Asset, AssetType
from ..core.storage import FileStorage
from ..utils.logger import get_logger

if TYPE_CHECKING:
    from ..core.models import AssetMaster
    from .asset_search_service import AssetSearchService

logger = get_logger("fcli.watchlist")


class WatchlistService:
    """自选股管理服务。

    支持两种添加入口：
    - ``add_assets(codes)`` —— 精确代码入口（保留向后兼容）。新增 ``asset_search_service``
      注入后，未知 code 会触发搜索兜底；搜索仍无结果则显式抛 ``AssetNotFoundError``
      （R12：不静默成功）。
    - ``add_by_search(query, interactive)`` —— 模糊名称搜索入口，返回成功添加的 code 列表。
    """

    def __init__(
        self,
        storage: StorageABC | None = None,
        asset_search_service: AssetSearchService | None = None,
        fund_probe: QuoteSourceABC | None = None,
    ):
        self._storage: StorageABC = storage or FileStorage()
        self._asset_search_service = asset_search_service
        self._fund_probe = fund_probe

    async def list_assets(self) -> list[Asset]:
        return await self._storage.load()

    async def add_assets(self, codes: list[str]) -> int:
        """按精确代码批量添加。

        - 已知 code（已在 watchlist / probe 命中 / search 命中）→ 直接 add
        - 未知 code（探针未解析 + search 也找不到）→ 抛 ``AssetNotFoundError``（R12）

        Note: 当 ``asset_search_service`` 未注入时，保留旧静默行为（向后兼容，
        供 offline / 单元测试使用）。
        """
        if not codes:
            return 0

        added = 0
        for code in codes:
            asset = code_mapper.create_asset(code)
            asset = await self._resolve_type(asset)

            # 探针未补全 name（仍为 code 大写）→ 尝试搜索兜底 / 显式失败
            if asset.name == asset.code:
                asset = await self._enrich_or_fail(asset, code)

            if await self._storage.add(asset):
                added += 1
        return added

    async def add_by_search(
        self,
        query: str,
        interactive: bool = True,
    ) -> list[str]:
        """通过模糊搜索添加资产（自动选第一个候选）。

        服务层只做 "搜索 + 加第一个候选"。多结果交互（让用户挑索引）是 CLI 层
        的视图责任 —— CLI 在 ``interactive=True`` 且 >1 候选时，应直接调
        ``asset_search_service.search`` 自行渲染表格 + IntPrompt，选中后调
        ``add_asset_master``。本方法始终取首个候选。

        流程：
        1. 调 ``AssetSearchService.search(query)`` 拿候选
        2. 0 结果 → 抛 ``AssetNotFoundError`` (R12: 不静默成功)
        3. ≥1 结果 → 取第一个候选拼成 Asset 加入 watchlist

        参数 ``interactive`` 仅作为 intent marker（保留接口稳定），
        不影响 "选第一个候选" 的行为；测试用 ``interactive=False`` 表示
        "auto-pick first"。

        返回：成功添加的 code 列表（已存在 watchlist 中的 code 会被跳过，返回空 list）。

        Raises:
            AssetNotFoundError: 搜索 0 结果，或 ``asset_search_service`` 未注入。
        """
        if self._asset_search_service is None:
            raise AssetNotFoundError(
                f"搜索服务未注入，无法搜索 '{query}'",
                error_code=ErrorCode.ASSET_NOT_FOUND,
                context={"query": query},
            )

        candidates = await self._asset_search_service.search(query)
        if not candidates:
            raise AssetNotFoundError(
                f"未找到匹配 '{query}' 的资产",
                error_code=ErrorCode.ASSET_NOT_FOUND,
                context={"query": query},
            )

        # 服务层只做 "搜索 + 加第一个候选"。多结果交互（让用户挑索引）是 CLI 层
        # 的视图责任 —— CLI 在 ``interactive=True`` 且 >1 候选时，应直接调
        # ``asset_search_service.search`` 自行渲染表格 + IntPrompt，选中后调
        # ``add_asset_master``。此处统一取第一个候选。
        _ = interactive  # intent marker，服务层不消费
        return await self.add_asset_master(candidates[0])

    async def add_asset_master(self, master: AssetMaster) -> list[str]:
        """将一个 ``AssetMaster``（搜索结果）转成 ``Asset`` 并加入 watchlist。

        供 CLI 在多结果交互选中后调用。返回成功添加的 code 列表；
        若该 code 已在 watchlist 中（idempotent），返回空 list。
        """
        code_upper = master.code.upper()
        # 利用 code_mapper 生成 api_code，再用 AssetMaster 信息覆盖 name/type/market
        scaffold = code_mapper.create_asset(master.code)
        asset = scaffold.model_copy(
            update={
                "name": master.name,
                "type": master.asset_type,
                "market": master.market,
                "code": code_upper,
            }
        )
        if await self._storage.add(asset):
            return [code_upper]
        return []

    async def _enrich_or_fail(self, asset: Asset, code: str) -> Asset:
        """探针未解析 name 时，尝试通过 ``asset_search_service`` 补全 / 验证。

        - 搜索服务未注入 → 返回原 asset（保留旧行为，向后兼容）
        - 搜索命中 → 用首个结果覆盖 name/type/market
        - 搜索无结果 → 抛 ``AssetNotFoundError`` (R12)
        """
        if self._asset_search_service is None:
            return asset

        candidates = await self._asset_search_service.search(code)
        if not candidates:
            raise AssetNotFoundError(
                f"未知代码 '{code}'（既不在 watchlist，搜索也找不到）",
                error_code=ErrorCode.ASSET_NOT_FOUND,
                context={"code": code},
            )

        first = candidates[0]
        return asset.model_copy(
            update={
                "name": first.name,
                "type": first.asset_type,
                "market": first.market,
            }
        )

    async def _resolve_type(self, asset: Asset) -> Asset:
        """基金代码补全：歧义代码（0 开头）探针验证 type；明确基金代码（159xxx 等）
        name 仍为 code 时探针补全 name。探针不可用或返回空时不阻断 add 流程。"""
        if not self._fund_probe:
            return asset

        # 歧义代码：既可能是股票也可能是基金，探针验证并改判 type + 补全 name
        if asset.type == AssetType.STOCK and code_mapper.is_fund_ambiguous(asset.code):
            return await self._probe_and_resolve(asset, flip_to_fund=True)

        # 明确基金代码：name 仍为 code 时探针补全 name（fundgz 对部分 LOF/ETF 无数据，失败时保留 code）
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
