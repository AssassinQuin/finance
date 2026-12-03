"""行情源能力抽象基类。"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

from fcli.models import DataKind

if TYPE_CHECKING:
    from fcli.models import Asset, Quote


class QuoteSourceABC(ABC):
    """行情源能力接口：name + supports + validate + fetch。

    data_kinds 声明该源产出的数据种类（realtime/estimate/daily_nav）。
    """

    data_kinds: ClassVar[set[DataKind]] = {DataKind.REALTIME}

    @property
    @abstractmethod
    def name(self) -> str:
        """源名（quote_priority 配置引用）。"""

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


__all__ = ["QuoteSourceABC"]
