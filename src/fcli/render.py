"""Rich 渲染层：表格/面板 + run_command（原 4 个 presenter/utils 合并）。"""

from collections.abc import Coroutine
from datetime import datetime
from typing import Any, TypeVar

import typer
from rich import box
from rich.console import Console
from rich.table import Table

from fcli.models import Asset, DataKind, Quote

T = TypeVar("T")

console = Console()

MARKET_MAP = {"CN": "沪深", "HK": "港股", "US": "美股", "GLOBAL": "全球"}
TYPE_MAP = {
    "STOCK": "股票",
    "FUND": "基金",
    "INDEX": "指数",
    "FOREX": "外汇",
    "BOND": "债券",
    "GOLD": "黄金",
    "ETF": "ETF",
}
TYPE_COLOR = {"STOCK": "green", "FUND": "yellow", "INDEX": "blue", "GOLD": "gold3"}


class BasePresenter:
    @classmethod
    def _get_display_maps(cls) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
        return MARKET_MAP, TYPE_MAP, TYPE_COLOR

    @staticmethod
    def _get_market_display(market_value: str) -> str:
        market_map, _, _ = BasePresenter._get_display_maps()
        return market_map.get(market_value, market_value)

    @staticmethod
    def _get_type_display(type_value: str) -> tuple[str, str]:
        _, type_map, type_color = BasePresenter._get_display_maps()
        type_cn = type_map.get(type_value, type_value)
        color = type_color.get(type_value, "white")
        return type_cn, color

    @staticmethod
    def _format_change(val: float | None) -> str:
        if val is None:
            return "-"
        rounded = round(val, 1)
        if rounded == 0:
            return "0.0"
        if rounded > 0:
            return f"[bold red]+{rounded:.1f}[/bold red]"
        return f"[bold green]{rounded:.1f}[/bold green]"

    @staticmethod
    def _format_change_compact(val: float | None) -> str:
        if val is None:
            return "[dim]-[/dim]"
        rounded = round(val, 1)
        if rounded == 0:
            return "0.0"
        if rounded > 0:
            return f"[red]+{rounded:.1f}[/red]"
        return f"[green]{rounded:.1f}[/green]"

    @staticmethod
    def print_success(message: str):
        console.print(f"[green]{message}[/green]")

    @staticmethod
    def print_error(message: str):
        console.print(f"[red]{message}[/red]")

    @staticmethod
    def print_warning(message: str):
        console.print(f"[yellow]{message}[/yellow]")

    @staticmethod
    def print_info(message: str):
        console.print(f"[dim]{message}[/dim]")

    @staticmethod
    def status(message: str):
        return console.status(f"[bold green]{message}[/bold green]")


class QuotePresenter(BasePresenter):
    @staticmethod
    def print_asset_table(assets: list[Asset]):
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("代码", justify="left", style="green", min_width=6, no_wrap=True)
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
    def print_quote_table(
        quotes: list[Quote],
        *,
        premium: dict[str, float] | None = None,
        cumret: dict[str, float] | None = None,
        pct: dict[str, dict[str, float | None]] | None = None,
    ):
        """自选行情表（增强版）。

        Args:
            premium: 场内 ETF 最新折溢价率（code → %，正=溢价）。
            cumret: 自添加以来累计收益（code → %）。
            pct: 历史位置百分位（code → {ytd/three_year/five_year: 0-100}）。
        """
        premium = premium or {}
        cumret = cumret or {}
        pct = pct or {}
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green", min_width=6, no_wrap=True)
        table.add_column("名称", justify="left", no_wrap=True, max_width=12)
        table.add_column("价", justify="right")
        table.add_column("涨跌", justify="right")
        table.add_column("振幅", justify="right", style="dim")
        table.add_column("累计", justify="right")
        table.add_column("溢价", justify="right")
        table.add_column("今年", justify="right", style="dim")
        table.add_column("3年", justify="right", style="dim")
        table.add_column("5年", justify="right", style="dim")
        table.add_column("时间", justify="right", style="dim")
        table.add_column("状态", justify="center")

        sorted_quotes = sorted(quotes, key=lambda q: q.change_percent, reverse=True)

        for i, quote in enumerate(sorted_quotes, 1):
            change_str = f"{quote.change_percent:+.2f}%"
            if quote.change_percent > 0:
                change_style = "bold red"
            elif quote.change_percent < 0:
                change_style = "bold green"
            else:
                change_style = "white"

            type_cn, type_color = QuotePresenter._get_type_display(quote.type.value)
            status_text, status_style = QuotePresenter._get_status_display(quote.data_kind)
            if quote.data_kind is DataKind.ESTIMATE and QuotePresenter._is_stale(quote):
                status_text, status_style = "估值⚠", "yellow"

            # 日内振幅（仅场内有值）
            if quote.high and quote.low and quote.low > 0:
                day_range = f"{(quote.high - quote.low) / quote.low * 100:.1f}%"
            else:
                day_range = "-"

            # 累计收益（自添加）
            cum = cumret.get(quote.code)
            cum_str = f"{cum:+.2f}%" if cum is not None else "-"

            # 历史位置百分位（今年/3年/5年，色带：≥80 红 / ≥60 黄 / 其余绿）
            pct_w = pct.get(quote.code, {})

            def _pct_fmt(key: str) -> str:
                v = pct_w.get(key)
                if v is None:
                    return "-"
                style = "red" if v >= 80 else ("yellow" if v >= 60 else "green")
                return f"[{style}]{v:.0f}[/{style}]"

            # 偏离（估值行，etf88 溯源）/ 溢价（场内 ETF）
            extra = quote.extra or {}
            if quote.data_kind is DataKind.ESTIMATE and extra.get("deviation") not in (None, "", "---"):
                spread_str = f"±{extra['deviation']}%"
            elif quote.code in premium:
                p = premium[quote.code]
                spread_str = f"[{'red' if p > 0 else 'green'}]{p:+.2f}%[/{'red' if p > 0 else 'green'}]"
            else:
                spread_str = "-"

            name = quote.name
            if (extra := quote.extra or {}).get("price_cny"):
                name = f"{name} ¥{extra['price_cny']}"

            table.add_row(
                str(i),
                quote.code,
                name,
                f"{quote.price:.2f}",
                f"[{change_style}]{change_str}[/{change_style}]",
                day_range,
                cum_str,
                spread_str,
                _pct_fmt("ytd"),
                _pct_fmt("three_year"),
                _pct_fmt("five_year"),
                quote.update_time.strftime("%H:%M"),
                f"[{status_style}]{status_text}[/{status_style}]",
            )
        console.print(table)
        QuotePresenter._print_summary(quotes)

    @staticmethod
    def _is_stale(quote: Quote, threshold_minutes: int = 15) -> bool:
        """估值时间距今超过阈值视为陈旧（etf88 为 naive 北京时间，用 naive now 比较）。"""

        age = datetime.now() - quote.update_time
        return age.total_seconds() > threshold_minutes * 60

    @staticmethod
    def _print_summary(quotes: list[Quote]) -> None:
        """汇总行：平均涨跌幅 + 涨跌家数。"""
        if not quotes:
            return
        changes = [q.change_percent for q in quotes]
        avg = sum(changes) / len(changes)
        n_up = sum(1 for c in changes if c > 0)
        n_down = sum(1 for c in changes if c < 0)
        n_flat = len(changes) - n_up - n_down
        avg_style = "red" if avg > 0 else ("green" if avg < 0 else "white")
        console.print(
            f"📊 平均 [{avg_style}]{avg:+.2f}%[/{avg_style}] ｜ 涨{n_up} 跌{n_down} 平{n_flat}（共{len(quotes)}）",
            style="dim",
        )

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
        table.add_column("代码", justify="left", style="green", min_width=6, no_wrap=True)
        table.add_column("名称", justify="left")
        table.add_column("市场", justify="center")
        table.add_column("类型", justify="center")
        table.add_column("API Code", justify="left", style="dim")

        for asset in assets:
            market_cn = QuotePresenter._get_market_display(asset.market.value)
            type_cn, _ = QuotePresenter._get_type_display(asset.type.value)

            table.add_row(asset.code, asset.name, market_cn, type_cn, asset.api_code)
        console.print(table)


# ── run_command（原 utils/command.py）──


def run_command(coro: Coroutine[Any, Any, T], error_msg: str) -> T:
    from fcli.http import http_client, run_async

    try:
        return run_async(coro)
    except Exception as e:
        ConsolePresenter.print_error(f"{error_msg}: {e}")
        raise typer.Exit(1) from e
    finally:
        run_async(http_client.close())


class ConsolePresenter(QuotePresenter):
    """对外统一渲染入口（v6：单 presenter）。"""


# ── premium 表格（v6 渲染归位，原 cli.py）──


def print_premium_stats(stats: dict[str, dict]) -> None:
    """当日溢价率在 今年/近3年/历史 的百分位表（CDF 语义：值 ≤ 当日的比例）。"""
    table = Table(title="当日溢价百分位")
    table.add_column("代码", style="green")
    table.add_column("当日溢价", justify="right")
    table.add_column("今年", justify="right")
    table.add_column("近3年", justify="right")
    table.add_column("历史", justify="right")

    def _fmt(w: dict) -> str:
        p = w["percentile"]
        if p is None:
            return "-"
        style = "red" if p >= 80 else ("yellow" if p >= 60 else "green")
        return f"[{style}]{p:.0f}%[/{style}] ({w['n']}天)"

    for s in stats.values():
        table.add_row(
            s["etf_code"],
            f"{s['latest_rate']:+.2f}% ({s['latest_date']})",
            _fmt(s["ytd"]),
            _fmt(s["three_year"]),
            _fmt(s["all"]),
        )
    Console().print(table)


def print_premium_table(records, *, saved: bool = True) -> None:
    """Print the most recent records returned by a premium-history update."""
    if not records:
        ConsolePresenter.print_warning("未获取到 ETF 折溢价记录")
        return

    table = Table(title="ETF 折溢价历史")
    table.add_column("代码", style="green")
    table.add_column("名称")
    table.add_column("日期", justify="center")
    table.add_column("收盘价", justify="right")
    table.add_column("单位净值", justify="right")
    table.add_column("折溢价率", justify="right")

    for record in records[-30:]:
        rate_color = "red" if record.premium_rate > 0 else "green"
        table.add_row(
            record.etf_code,
            record.etf_name,
            record.trade_date.isoformat(),
            f"{record.close_price:.4f}",
            f"{record.nav:.4f}",
            f"[{rate_color}]{record.premium_rate:+.2f}%[/{rate_color}]",
        )

    Console().print(table)
    if saved:
        ConsolePresenter.print_success(f"已获取 {len(records)} 条记录并写入数据库")
    else:
        ConsolePresenter.print_warning(f"已获取 {len(records)} 条记录，但数据库写入不完整")
