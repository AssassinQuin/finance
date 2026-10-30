"""Data Source Abstract Interfaces.

Defines contracts for data source services.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

from ..models.base import DataKind

if TYPE_CHECKING:
    from ..models import Asset, ExchangeRate, Quote


class DataSourceABC(ABC):
    """Abstract base class for all data sources."""

    @property
    @abstractmethod
    def name(self) -> str:
        pass


class QuoteSourceABC(DataSourceABC):
    """Abstract base class for quote sources（能力声明版）."""

    data_kinds: ClassVar[set[DataKind]] = {DataKind.REALTIME}

    async def supports(self, asset: "Asset") -> bool:
        """该源是否受理此资产；默认全部受理，子类按自身规则覆写。"""
        return True

    def validate(self, quote: "Quote") -> bool:
        """内容 schema 验证（200+软404 只能靠内容识别，不靠 HTTP 状态）。

        默认规则：price>0 且 code/name 非空。子类可加强。
        """
        return bool(quote.price and quote.price > 0 and quote.code and quote.name)

    @abstractmethod
    async def fetch_single(self, asset: "Asset") -> "Quote | None":
        pass

    @abstractmethod
    async def fetch_all(self, assets: "list[Asset]") -> "list[Quote]":
        pass


class ForexSourceABC(DataSourceABC):
    """Abstract base class for forex rate sources."""

    @abstractmethod
    async def fetch_rate(self, base_currency: str, quote_currency: str) -> "ExchangeRate | None":
        pass


__all__ = [
    "DataSourceABC",
    "ForexSourceABC",
    "QuoteSourceABC",
]
