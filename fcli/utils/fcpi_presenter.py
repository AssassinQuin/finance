"""FCPI presenter —— rich 渲染金融危机压力指数报告。"""

import plotext as plt
from rich import box
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from .base_presenter import BasePresenter, console

# status 字符串 → (emoji, rich color)
_STATUS_STYLE = {
    "green": ("🟢", "green"),
    "yellow": ("🟡", "yellow"),
    "red": ("🔴", "bold red"),
}


def _status_text(status: str) -> str:
    emoji, color = _STATUS_STYLE.get(status, ("⚪", "white"))
    return f"[{color}]{emoji}[/{color}]"


class FCPIPresenter(BasePresenter):
    @staticmethod
    def print_fcpi_report(analysis: dict):
        if not analysis:
            FCPIPresenter.print_error("暂无 FCPI 数据。")
            return

        total = analysis["total_score"]
        level = analysis["level"]
        status = analysis.get("status", "green")
        _, total_color = _STATUS_STYLE.get(status, ("⚪", "white"))

        # ① 概览 Panel
        overview = (
            f"总分: [{total_color}]{total:.1f}/100[/{total_color}]  "
            f"等级: [{total_color}]{level}[/{total_color}]\n"
            f"日期: {analysis.get('snapshot_date', '-')}\n"
            f"灯: {_status_text(status)}  "
            f"阈值: 🟢<{analysis['thresholds']['green']} / "
            f"🟡{analysis['thresholds']['green']}-{analysis['thresholds']['yellow']} / "
            f"🔴>={analysis['thresholds']['yellow']}"
        )
        console.print(
            Panel(
                overview,
                title="[bold yellow]💥 金融危机压力指数 (FCPI)[/bold yellow]",
                border_style=total_color,
            )
        )

        # ② warning（脆弱性 vs 触发判断）
        console.print(
            Panel(analysis.get("warning", ""), title="[bold]脆弱性判断[/bold]", border_style="cyan")
        )

        # ③ 维度 Table
        dim_table = Table(
            box=box.SIMPLE, header_style="bold cyan", title="5 维度压力分解"
        )
        dim_table.add_column("维度", justify="left")
        dim_table.add_column("得分", justify="right", style="bold")
        dim_table.add_column("权重", justify="right")
        dim_table.add_column("灯", justify="center")
        dim_table.add_column("红旗", justify="center")

        for _dim_key, info in analysis["dimensions"].items():
            red_count = info.get("red_count", 0)
            total = info.get("total", 0)
            red_str = (
                f"[bold red]🔴 {red_count}/{total}[/bold red]"
                if red_count > 0
                else f"[dim]0/{total}[/dim]"
            )
            dim_table.add_row(
                info["name"],
                f"{info['score'] * 100:.0f}",
                f"{info['weight'] * 100:.0f}%",
                _status_text(info["status"]),
                red_str,
            )
        console.print(dim_table)

        # ④ 指标 Table（含数据源标注，便于核对原文核实状态）
        ind_table = Table(
            box=box.SIMPLE, header_style="bold cyan", title="指标明细（含数据源标注）"
        )
        ind_table.add_column("指标", justify="left")
        ind_table.add_column("维度", justify="center", style="dim")
        ind_table.add_column("当前值", justify="right")
        ind_table.add_column("得分", justify="right")
        ind_table.add_column("灯", justify="center")
        ind_table.add_column("数据源", justify="center")
        ind_table.add_column("override key", justify="left", style="cyan")

        for ind in analysis["indicators"]:
            value_str = f"{ind['value']:.1f}" if ind["value"] is not None else "[dim]N/A[/dim]"
            ind_table.add_row(
                ind["name"],
                ind["dimension"],
                value_str,
                f"{ind['score'] * 100:.0f}",
                _status_text(ind["status"]),
                escape(ind["source_tag"]),
                ind["key"],
            )
        console.print(ind_table)

        # ⑤ 数据源标注说明
        console.print(
            "[dim]"
            + escape("数据源标注: [live]=自动抓取原文  [默认]=配置默认值  [override]=命令行覆盖  [推算]=由其他指标计算")
            + "[/dim]"
        )
        # ⑥ 需手动获取的指标（指引去哪查真实值）
        console.print(
            Panel(
                escape("[默认] 指标需用 --override 覆盖（key 见上表 override key 列）:") + "\n"
                "[cyan]basis_trade[/cyan] / [cyan]hf_treasury[/cyan]  ← Fed FEDS Notes (季度, federalreserve.gov/econres/feds-notes.htm)\n"
                "[cyan]private_credit[/cyan]              ← BIS AER (季度, bis.org/publ/arpdf)\n"
                "[cyan]move[/cyan]                        ← ICE/新闻 (月度, 搜 'MOVE index current')\n"
                "[dim]完整说明见 README FCPI 章节[/dim]",
                title="[bold]手动数据源[/bold]",
                border_style="dim",
            )
        )

    @staticmethod
    def print_fcpi_chart(history: list[dict]):
        """FCPI 历史趋势图（plotext）"""
        if not history:
            return

        dates = [h["date"] for h in history]
        values = [h["value"] for h in history]

        plt.clf()
        plt.date_form("Y-m-d")
        plt.plot(dates, values, color="red")

        # 阈值参考线（40 黄 / 65 红）
        plt.hline(40, color="yellow")
        plt.hline(65, color="red")

        plt.title("FCPI 金融危机压力指数 历史趋势")
        plt.xlabel("日期")
        plt.ylabel("总分 (0-100)")
        plt.theme("dark")
        plt.plotsize(100, 30)
        plt.show()

        console.print("  [red]●[/red] FCPI 总分   [yellow]-[/yellow] 警惕线(40)   [red]-[/red] 危机线(65)")
