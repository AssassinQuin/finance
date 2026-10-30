"""SourceRegistry —— 按配置优先序 + supports 过滤生成候选源链."""

from __future__ import annotations

from ..core.interfaces.source import QuoteSourceABC
from ..core.models import Asset
from ..utils.logger import quote_logger as logger


class SourceRegistry:
    """行情源注册表。

    sources 注册序仅作兜底排序；candidates 的顺序以 priority（配置
    quote_priority）为准，未列入 priority 的源排在链尾（按注册序）。
    """

    def __init__(self, sources: list[QuoteSourceABC], priority: list[str]):
        self._sources = list(sources)
        self._priority = list(priority)

    def _ordered(self) -> list[QuoteSourceABC]:
        rank = {name: i for i, name in enumerate(self._priority)}
        return sorted(self._sources, key=lambda s: (rank.get(s.name, len(rank)),))

    async def candidates(self, asset: Asset) -> list[QuoteSourceABC]:
        """返回受理该资产的源链（有序）。supports 抛异常视为不受理并留痕。"""
        chain = []
        for source in self._ordered():
            try:
                if await source.supports(asset):
                    chain.append(source)
            except Exception as e:  # R12：不静默吞
                logger.warning(f"supports() failed for source={source.name} asset={asset.code}: {e}")
        return chain
