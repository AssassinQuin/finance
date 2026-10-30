from rich import box
from rich.panel import Panel
from rich.table import Table

from ..core.models import AssetMaster, ExchangeRate
from .base_presenter import BasePresenter, console


class FundPresenter(BasePresenter):
    @staticmethod
    def print_fund_table(funds: list[AssetMaster]):
        type_labels = {"INDEX": "指数基金(场外)", "ETF": "场内ETF", "FUND": "场外基金"}
        table = Table(
            box=box.SIMPLE,
            header_style="bold cyan",
            title="基金列表",
        )
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green", width=8)
        table.add_column("名称", justify="left", width=30)
        table.add_column("类型", justify="center", width=16)
        table.add_column("投资类型", justify="center", width=10)
        table.add_column("管理费", justify="right", width=8)
        table.add_column("托管费", justify="right", width=8)

        for i, fund in enumerate(funds, 1):
            extra = fund.extra or {}
            fund_type = str(extra.get("fund_type", "FUND"))
            type_color = {"INDEX": "blue", "ETF": "yellow", "FUND": "magenta"}.get(fund_type, "white")
            type_label = type_labels.get(fund_type, fund_type)
            invest = extra.get("invest_type")
            invest_str = invest if invest else "-"
            mgmt_fee = extra.get("management_fee")
            custody_fee = extra.get("custody_fee")
            mgmt_fee_str = f"{mgmt_fee * 100:.2f}%" if mgmt_fee else "-"
            custody_fee_str = f"{custody_fee * 100:.2f}%" if custody_fee else "-"

            table.add_row(
                str(i),
                fund.code,
                fund.name[:28] + "..." if len(fund.name) > 30 else fund.name,
                f"[{type_color}]{type_label}[/{type_color}]",
                invest_str,
                mgmt_fee_str,
                custody_fee_str,
            )
        console.print(table)

    @staticmethod
    def print_fund_detail(fund: AssetMaster):
        type_labels = {"INDEX": "指数基金(场外)", "ETF": "场内ETF", "FUND": "场外基金"}
        extra = fund.extra or {}
        fund_type = str(extra.get("fund_type", "FUND"))
        type_label = type_labels.get(fund_type, fund_type)
        invest = extra.get("invest_type")

        lines = []
        lines.append(f"[bold cyan]{fund.code}[/bold cyan] - {fund.name}")
        lines.append("")
        lines.append("[bold]基本信息[/bold]")
        lines.append(f"  基金类型: {type_label}")
        lines.append(f"  投资类型: {invest if invest else '-'}")
        lines.append(f"  市场: {fund.market.value}")
        lines.append(f"  基金公司: {extra.get('fund_company') or '-'}")
        lines.append(f"  跟踪标的: {extra.get('tracking_index') or '-'}")
        lines.append(f"  成立日期: {extra.get('inception_date') or '-'}")
        lines.append("")
        lines.append("[bold]费用信息[/bold]")
        mgmt_fee = extra.get("management_fee")
        custody_fee = extra.get("custody_fee")
        lines.append(f"  管理费: {mgmt_fee * 100:.4f}% ({mgmt_fee})" if mgmt_fee else "  管理费: -")
        lines.append(f"  托管费: {custody_fee * 100:.4f}% ({custody_fee})" if custody_fee else "  托管费: -")

        console.print(Panel("\n".join(str(x) for x in lines), border_style="cyan"))


class ForexPresenter(BasePresenter):
    @staticmethod
    def print_exchange_rate(rate: ExchangeRate):
        from .currency import get_currency_name

        cn_name = get_currency_name(rate.quote_currency)
        console.print(
            Panel(
                f"[bold]{rate.base_currency}/{rate.quote_currency}[/bold] ({cn_name}): [cyan]{rate.rate:.4f}[/cyan]\n"
                f"数据源: {rate.source or 'N/A'}",
                title="汇率查询结果",
                border_style="cyan",
            )
        )

    @staticmethod
    def print_exchange_rates(rates: list[ExchangeRate], base: str):
        from .currency import get_currency_name

        table = Table(
            box=box.SIMPLE,
            header_style="bold cyan",
            title=f"{base} 汇率表",
        )
        table.add_column("货币对", justify="left", style="green")
        table.add_column("货币", justify="left", style="dim")
        table.add_column("汇率", justify="right", style="bold")

        for rate in rates:
            cn_name = get_currency_name(rate.quote_currency)
            table.add_row(
                f"{rate.base_currency}/{rate.quote_currency}",
                cn_name,
                f"{rate.rate:.4f}",
            )
        console.print(table)
