from rich import box
from rich.table import Table

from ..core.models import Asset, DataKind, Quote
from .base_presenter import BasePresenter, console
from .time_util import DATETIME_FORMAT


class QuotePresenter(BasePresenter):
    @staticmethod
    def print_asset_table(assets: list[Asset]):
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("代码", justify="left", style="green")
        table.add_column("名称", justify="left")
        table.add_column("市场", justify="center")
        table.add_column("类型", justify="center")

        for asset in assets:
            market_cn = QuotePresenter._get_market_display(asset.market.value)
            type_cn, type_color = QuotePresenter._get_type_display(asset.type.value)

            table.add_row(
                asset.code,
                asset.name,
                market_cn,
                f"[{type_color}]{type_cn}[/{type_color}]",
            )
        console.print(table)

    @staticmethod
    def print_quote_table(quotes: list[Quote]):
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green")
        table.add_column("名称", justify="left")
        table.add_column("最新价", justify="right")
        table.add_column("涨跌幅", justify="right")
        table.add_column("更新时间", justify="right")
        table.add_column("状态", justify="center")
        table.add_column("市场", justify="center")
        table.add_column("类型", justify="center")

        sorted_quotes = sorted(quotes, key=lambda q: q.change_percent, reverse=True)

        for i, quote in enumerate(sorted_quotes, 1):
            change_str = f"{quote.change_percent:+.2f}%"
            if quote.change_percent > 0:
                change_style = "bold red"
            elif quote.change_percent < 0:
                change_style = "bold green"
            else:
                change_style = "white"

            market_cn = QuotePresenter._get_market_display(quote.market.value)
            type_cn, type_color = QuotePresenter._get_type_display(quote.type.value)
            status_text, status_style = QuotePresenter._get_status_display(quote.data_kind)

            table.add_row(
                str(i),
                quote.code,
                quote.name,
                f"{quote.price:.2f}",
                f"[{change_style}]{change_str}[/{change_style}]",
                quote.update_time.strftime(DATETIME_FORMAT),
                f"[{status_style}]{status_text}[/{status_style}]",
                market_cn,
                f"[{type_color}]{type_cn}[/{type_color}]",
            )
        console.print(table)

    @staticmethod
    def _get_status_display(data_kind: DataKind) -> tuple[str, str]:
        """根据 quote.data_kind 返回状态文字与 rich style。

        估值（盘中估算，非官方）标注「估值」；净值（日频）标注「净值」；实时价显示「实时」。
        """
        if data_kind is DataKind.ESTIMATE:
            return "估值", "yellow"
        if data_kind is DataKind.DAILY_NAV:
            return "净值", "dim"
        return "实时", "white"

    @staticmethod
    def print_search_table(assets: list[Asset]):
        table = Table(box=box.SIMPLE, header_style="bold cyan", title="搜索结果")
        table.add_column("代码", justify="left", style="green")
        table.add_column("名称", justify="left")
        table.add_column("市场", justify="center")
        table.add_column("类型", justify="center")
        table.add_column("API Code", justify="left", style="dim")

        for asset in assets:
            market_cn = QuotePresenter._get_market_display(asset.market.value)
            type_cn, _ = QuotePresenter._get_type_display(asset.type.value)

            table.add_row(asset.code, asset.name, market_cn, type_cn, asset.api_code)
        console.print(table)
