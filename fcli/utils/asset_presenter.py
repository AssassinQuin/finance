"""Asset search result presenter（统一资产搜索结果渲染）。"""

from rich import box
from rich.table import Table

from ..core.models import AssetMaster
from .base_presenter import BasePresenter, console

_TYPE_LABELS = {"STOCK": "股票", "FUND": "基金", "INDEX": "指数"}
_TYPE_COLORS = {"STOCK": "green", "FUND": "yellow", "INDEX": "blue"}


class AssetPresenter(BasePresenter):
    @staticmethod
    def print_asset_master_table(assets: list[AssetMaster], title: str = "资产搜索结果"):
        """渲染统一资产搜索结果（股票/基金/指数混合）。"""
        table = Table(box=box.SIMPLE, header_style="bold cyan", title=title)
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green", width=10)
        table.add_column("名称", justify="left", width=30)
        table.add_column("类型", justify="center", width=8)
        table.add_column("市场", justify="center", width=8)

        for i, a in enumerate(assets, 1):
            color = _TYPE_COLORS.get(a.asset_type.value, "white")
            label = _TYPE_LABELS.get(a.asset_type.value, a.asset_type.value)
            name = a.name[:28] + "..." if len(a.name) > 30 else a.name
            table.add_row(str(i), a.code, name, f"[{color}]{label}[/{color}]", a.market.value)
        console.print(table)
