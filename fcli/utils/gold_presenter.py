from rich import box
from rich.panel import Panel
from rich.table import Table

from ..core.models.gold import ChangeValue, CountryChange
from .base_presenter import BasePresenter, console


class GoldPresenter(BasePresenter):
    @staticmethod
    def print_gold_report(data: dict):
        if not data:
            GoldPresenter.print_error("暂无黄金储备数据。")
            return

        reserves_table = Table(
            box=box.SIMPLE,
            header_style="bold yellow",
            title="全球 Top 20 央行黄金储备",
        )
        reserves_table.add_column("排名", justify="center", style="dim", width=4)
        reserves_table.add_column("国家/组织", justify="left", width=16)
        reserves_table.add_column("储备量(吨)", justify="right", style="bold", width=12)
        reserves_table.add_column("同比", justify="right", width=10)
        reserves_table.add_column("年初至今", justify="right", width=10)
        reserves_table.add_column("月趋势(吨)", justify="right", width=10)
        reserves_table.add_column("R²", justify="right", width=6)
        reserves_table.add_column("数据日期", justify="center", style="dim", width=8)

        reserves = data.get("reserves", [])
        for i, r in enumerate(reserves, 1):
            trend_r2 = r.get("trend_r2")
            trend_r2_str = f"{trend_r2:.2f}" if trend_r2 is not None else "-"
            reserves_table.add_row(
                str(i),
                r.get("country", ""),
                f"{r.get('amount', 0):.1f}",
                GoldPresenter._format_change(r.get("yoy_change")),
                GoldPresenter._format_change(r.get("ytd_change")),
                GoldPresenter._format_change(r.get("monthly_trend")),
                trend_r2_str,
                r.get("date", ""),
            )

        console.print(reserves_table)

        balance = data.get("balance", {})
        if balance:
            balance_table = GoldPresenter._build_supply_demand_table(balance)
            console.print(balance_table)

        if data.get("last_update"):
            console.print(f"\n[dim]最后更新时间: {data['last_update']}[/dim]")

    @staticmethod
    def _build_supply_demand_table(balance: dict) -> Table:
        supply = balance.get("supply", {})
        demand = balance.get("demand", {})

        table = Table(
            box=box.SIMPLE,
            header_style="bold cyan",
            title=f"全球黄金供需平衡表 ({balance.get('period', 'N/A')})",
        )
        table.add_column("项目", justify="left")
        table.add_column("供应 (吨)", justify="right", style="green")
        table.add_column("项目", justify="left")
        table.add_column("需求 (吨)", justify="right", style="red")

        rows = [
            (
                "矿产金",
                supply.get("mine_production"),
                "金饰需求",
                demand.get("jewelry"),
            ),
            (
                "回收金",
                supply.get("recycling"),
                "科技工业",
                demand.get("technology"),
            ),
            (
                "净套期保值",
                supply.get("net_hedging"),
                "投资需求",
                demand.get("investment", {}).get("total"),
            ),
            ("", None, "央行净购入", demand.get("central_banks")),
            ("总供应", supply.get("total"), "总需求", demand.get("total")),
        ]

        for s_name, s_val, d_name, d_val in rows:
            s_val_str = f"{s_val:.1f}" if s_val is not None else ""
            d_val_str = f"{d_val:.1f}" if d_val is not None else ""
            table.add_row(s_name, s_val_str, d_name, d_val_str)

        return table

    @staticmethod
    def print_gold_supply_balance(balance: dict):
        if not balance:
            GoldPresenter.print_warning("暂无黄金供需数据")
            return

        balance_table = GoldPresenter._build_supply_demand_table(balance)
        console.print(Panel(balance_table, title="[bold yellow]黄金供需数据[/bold yellow]", border_style="yellow"))

    @staticmethod
    def print_gold_changes_table(changes: list[CountryChange]) -> None:
        """渲染所有国家 1/3/6/12 月储备变动汇总表。

        Args:
            changes: 已排序的变动列表（按 12m 绝对变动降序）。
        """
        if not changes:
            GoldPresenter.print_warning("暂无变动数据，请先 fcli gold -u 更新")
            return

        table = Table(
            box=box.SIMPLE,
            header_style="bold yellow",
            title="全球央行黄金储备变动汇总（按 12月绝对变动降序）",
        )
        table.add_column("排名", justify="center", style="dim", width=4)
        table.add_column("国家/组织", justify="left", width=18)
        table.add_column("当前储备(吨)", justify="right", style="bold", width=12)
        table.add_column("数据日期", justify="center", style="dim", width=10)
        table.add_column("1月变动", justify="right", width=18)
        table.add_column("3月变动", justify="right", width=18)
        table.add_column("6月变动", justify="right", width=18)
        table.add_column("12月变动", justify="right", style="bold cyan", width=18)

        for i, c in enumerate(changes, 1):
            table.add_row(
                str(i),
                c.country_name,
                f"{c.current_amount:.1f}",
                c.current_date,
                GoldPresenter._format_change_cell(c.change_1m),
                GoldPresenter._format_change_cell(c.change_3m),
                GoldPresenter._format_change_cell(c.change_6m),
                GoldPresenter._format_change_cell(c.change_12m),
            )
        console.print(table)

    @staticmethod
    def _format_change_cell(change: ChangeValue | None) -> str:
        """格式化变动单元格为 '+12.3 (+0.50%)' 格式。

        Args:
            change: 变动值；None 表示数据不足。

        Returns:
            带 rich 标记的字符串：增持红色 / 减持绿色 / 零白色 / 缺失灰色。
        """
        if change is None:
            return "[dim]-[/dim]"
        if change.absolute > 0:
            style = "bold red"
        elif change.absolute < 0:
            style = "bold green"
        else:
            style = "white"
        sign = "+" if change.absolute >= 0 else ""
        return f"[{style}]{sign}{change.absolute:.1f} ({sign}{change.percent * 100:.2f}%)[/{style}]"
