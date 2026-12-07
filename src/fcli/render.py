"""Rich 渲染层：表格/面板 + run_command（原 4 个 presenter/utils 合并）。"""

from collections.abc import Coroutine
from datetime import datetime
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

import typer
from rich import box
from rich.console import Console
from rich.table import Table
import logging

from fcli.codemap import code_mapper
from fcli.models import Asset, DataKind, Quote

T = TypeVar("T")
console = Console()
_CN_TZ = ZoneInfo("Asia/Shanghai")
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
        return (MARKET_MAP, TYPE_MAP, TYPE_COLOR)

    @staticmethod
    def _get_market_display(market_value: str) -> str:
        market_map, _, _ = BasePresenter._get_display_maps()
        return market_map.get(market_value, market_value)

    @staticmethod
    def _get_type_display(type_value: str) -> tuple[str, str]:
        _, type_map, type_color = BasePresenter._get_display_maps()
        type_cn = type_map.get(type_value, type_value)
        color = type_color.get(type_value, "white")
        return (type_cn, color)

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


SHORT_NAMES = {
    "008163": "红利低波50",
    "012708": "东方红红利",
    "007605": "300红利",
    "009656": "1-5国开",
    "008578": "东海短债",
    "007165": "1-3政金",
    "163806": "中银增利",
    "003376": "7-10国开",
    "000218": "黄金",
    "159612": "标普500",
    "159659": "纳指100",
}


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
            table.add_row(asset.code, asset.name, market_cn, f"[{type_color}]{type_cn}[/{type_color}]")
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
        table.add_column("名称", justify="left", no_wrap=True, max_width=10)
        table.add_column("价", justify="right", min_width=5)
        table.add_column("涨跌", justify="right", min_width=6)
        table.add_column("溢价", justify="right", min_width=7)
        table.add_column("1年", justify="right", style="dim", min_width=4)
        table.add_column("3年", justify="right", style="dim", min_width=4)
        table.add_column("5年", justify="right", style="dim", min_width=4)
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
                status_text, status_style = ("估值⚠", "yellow")
            if quote.high and quote.low and (quote.low > 0):
                day_range = f"{(quote.high - quote.low) / quote.low * 100:.1f}%"
            else:
                day_range = "-"
            cum = cumret.get(quote.code)
            cum_str = f"{cum:+.2f}%" if cum is not None else "-"
            pct_w = pct.get(quote.code, {})

            def _pct_fmt(window: dict, key: str) -> str:
                v = window.get(key)
                if v is None:
                    return "-"
                style = "red" if v >= 80 else "yellow" if v >= 60 else "green"
                return f"[{style}]{v:.0f}[/{style}]"

            extra = quote.extra or {}
            if quote.code in premium:
                p = premium[quote.code]
                spread_str = f"[{('red' if p > 0 else 'green')}]{p:+.2f}%[/{('red' if p > 0 else 'green')}]"
            elif (
                code_mapper.is_likely_listed(quote.code)
                and quote.data_kind is DataKind.ESTIMATE
                and extra.get("deviation") not in (None, "", "---")
            ):
                spread_str = f"±{extra['deviation']}%"
            else:
                spread_str = "-"
            name = quote.name
            if (extra := (quote.extra or {})).get("price_cny"):
                name = f"{name} ¥{extra['price_cny']}"
            # 时间列统一按北京显示：aware 时间（如净值 ts）转 CN，naive（市场本地）原样
            shown_at = quote.update_time
            if shown_at.tzinfo is not None:
                shown_at = shown_at.astimezone(_CN_TZ)
            table.add_row(
                str(i),
                quote.code,
                name,
                f"{quote.price:.2f}",
                f"[{change_style}]{change_str}[/{change_style}]",
                spread_str,
                _pct_fmt(pct_w, "one_year"),
                _pct_fmt(pct_w, "three_year"),
                _pct_fmt(pct_w, "five_year"),
            )
        console.print(table)
        QuotePresenter._print_summary(quotes)

    @staticmethod
    def print_rates_table(rows: list[dict]) -> None:
        """中国国债收益率表：期限 + 最新 + 1年/3年/5年分位。"""
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("期限", justify="center", min_width=5)
        table.add_column("最新", justify="right", min_width=7)
        table.add_column("1年%", justify="right", min_width=6)
        table.add_column("3年%", justify="right", min_width=6)
        table.add_column("5年%", justify="right", min_width=6)
        for r in rows:
            latest = r.get("latest")
            cells = [f"{latest:.2f}%" if latest is not None else "-"]
            for key in ("1年", "3年", "5年"):
                v = r.get(key)
                if v is None:
                    cells.append("-")
                else:
                    # 收益率分位高=便宜=好，低=贵=差
                    style = "bold green" if v >= 75 else "green" if v >= 50 else "yellow" if v >= 25 else "red"
                    cells.append(f"[{style}]{v:.0f}%[{style}]")
            table.add_row(r.get("tenor", ""), *cells)
        console.print(table)

    @staticmethod
    def print_compact_signal_table(rows: list[dict]) -> None:
        """默认 fin 的简洁表：代码/名称/现价/涨跌/信号/建议。"""
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green", min_width=6, no_wrap=True)
        table.add_column("名称", justify="left", no_wrap=True, max_width=10)
        table.add_column("现价", justify="right", min_width=6)
        table.add_column("涨跌", justify="right", min_width=7)
        table.add_column("信号", justify="left", max_width=10, no_wrap=True)
        table.add_column("建议", justify="center", min_width=9)
        for i, r in enumerate(rows, 1):
            advice = r.get("advice", "-")
            advice_style = {
                "可加仓": "bold green",
                "可买": "green",
                "持有": "white",
                "按计划定投": "white",
                "不加量": "yellow",
                "暂停/减仓": "bold red",
                "暂停新增": "bold red",
                "基础定投，不加速": "dim",
                "数据不足": "dim",
            }.get(advice, "white")
            change = r.get("change", "-")
            change_pct = r.get("change_pct")
            if change_pct is not None:
                change_style = "bold red" if change_pct > 0 else "bold green" if change_pct < 0 else "white"
                change = f"[{change_style}]{change}[/{change_style}]"
            table.add_row(
                str(i),
                r.get("code", ""),
                SHORT_NAMES.get(r.get("code", ""), r.get("name", "")),
                r.get("price", "-"),
                change,
                r.get("reason", "-"),
                f"[{advice_style}]{advice}[/{advice_style}]",
            )
        console.print(table)

    @staticmethod
    def print_signal_table(rows: list[dict]) -> None:
        """自选信号表：1年分位 + 安全值 + 建议。"""
        table = Table(box=box.SIMPLE, header_style="bold cyan")
        table.add_column("#", justify="center", style="dim", width=2)
        table.add_column("代码", justify="left", style="green", min_width=6, no_wrap=True)
        table.add_column("名称", justify="left", no_wrap=True, max_width=10)
        table.add_column("价/溢价", justify="right", min_width=7)
        table.add_column("趋势", justify="center", min_width=3)
        table.add_column("分位%", justify="right", min_width=5)
        table.add_column("安全", justify="right", min_width=4)
        table.add_column("建议", justify="center", min_width=9)
        table.add_column("理由", justify="left", max_width=13, no_wrap=True)
        for i, r in enumerate(rows, 1):
            p = r.get("pct")
            safety = r.get("safety")
            advice = r.get("advice", "-")
            if p is None:
                pct_str, safety_str = "-", "-"
            else:
                p_style = "red" if p >= 75 else "yellow" if p >= 50 else "green"
                s_style = "green" if safety >= 60 else "yellow" if safety >= 30 else "red"
                pct_str = f"[{p_style}]{p:.0f}%[/{p_style}]"
                safety_str = f"[{s_style}]{safety:.0f}[/{s_style}]"
            advice_style = {
                "可加仓": "bold green",
                "可买": "green",
                "持有": "white",
                "不加量": "yellow",
                "暂停/减仓": "bold red",
                "暂停新增": "bold red",
                "数据不足": "dim",
            }.get(advice, "white")
            table.add_row(
                str(i),
                r.get("code", ""),
                SHORT_NAMES.get(r.get("code", ""), r.get("name", "")),
                r.get("value", "-"),
                ("↑" if r.get("trend") else "↓" if r.get("trend") is False else "-"),
                pct_str,
                safety_str,
                f"[{advice_style}]{advice}[/{advice_style}]",
                r.get("reason", "-"),
            )
        console.print(table)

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
        avg_style = "red" if avg > 0 else "green" if avg < 0 else "white"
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
            return ("估值", "yellow")
        if data_kind is DataKind.DAILY_NAV:
            return ("净值", "dim")
        return ("实时", "white")


def run_command(coro: Coroutine[Any, Any, T], error_msg: str) -> T:
    from fcli.http import http_client, run_async

    logging.getLogger("aiohttp").setLevel(logging.ERROR)
    logging.getLogger("fcli").setLevel(logging.ERROR)

    try:
        return run_async(coro)
    except Exception as e:
        ConsolePresenter.print_error(f"{error_msg}: {e}")
        raise typer.Exit(1) from e
    finally:
        run_async(http_client.close())


class ConsolePresenter(QuotePresenter):
    """对外统一渲染入口（v6：单 presenter）。"""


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
        style = "red" if p >= 80 else "yellow" if p >= 60 else "green"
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


def print_gold_report(snapshot: Any) -> None:
    """打印黄金月度复核报告（金价与均线 / 宏观逆风 / 全球央行持仓）。"""
    out = Console()

    # 1. 伦敦金现货与 200 日均线信号
    if snapshot.price is not None:
        p = snapshot.price
        t_price = Table(title=f"伦敦金现货（{p.symbol} · 截至 {p.latest_date.isoformat()}）", box=box.SIMPLE)
        t_price.add_column("指标", style="cyan")
        t_price.add_column("数值", justify="right")
        t_price.add_column("说明", style="dim")

        day_str = f"{p.day_change_pct:+.2f}%" if p.day_change_pct is not None else "-"
        t_price.add_row("最新收盘（美元/盎司）", f"{p.close:,.2f}", f"日涨跌 {day_str}")
        if p.cny_per_gram is not None:
            t_price.add_row("折算人民币（元/克）", f"¥{p.cny_per_gram:,.2f}", "按 ECB USDCNY 换算")
        if p.ytd_pct is not None:
            ytd_color = "red" if p.ytd_pct > 0 else "green"
            t_price.add_row("年初至今 (YTD)", f"[{ytd_color}]{p.ytd_pct:+.2f}%[/{ytd_color}]", "相对上年末收盘")
        t_price.add_row(
            "52 周高点 / 回撤",
            f"{p.high_52w:,.2f} / [green]{p.drawdown_from_52w_pct:+.2f}%[/green]",
            f"盘中高点日 {p.high_52w_date.isoformat()}",
        )
        if p.ma50 is not None:
            t_price.add_row("50 日均线", f"{p.ma50:,.2f}", "")
        if p.ma200 is not None and p.vs_ma200_pct is not None:
            sig = "[bold red]已站上[/bold red]" if p.above_ma200 else "[yellow]仍在下方[/yellow]"
            t_price.add_row(
                "200 日均线（加仓信号②）",
                f"{p.ma200:,.2f} ({p.vs_ma200_pct:+.2f}%)",
                sig,
            )
        out.print(t_price)

    # 2. 宏观指标（FRED + ECB）
    if snapshot.macro:
        t_macro = Table(title="宏观与汇率（FRED / ECB）", box=box.SIMPLE)
        t_macro.add_column("指标", style="cyan")
        t_macro.add_column("最新值", justify="right")
        t_macro.add_column("年初至今", justify="right")
        t_macro.add_column("年内最高", justify="right", style="dim")
        t_macro.add_column("日期", justify="center", style="dim")

        for m in snapshot.macro:
            val_str = f"{m.latest_value:.2f}{m.unit}"
            if m.unit == "%" and m.ytd_change is not None:
                ytd_str = f"{m.ytd_change * 100:+.0f}bp"
            elif m.ytd_change_pct is not None:
                ytd_str = f"{m.ytd_change_pct:+.2f}%"
            else:
                ytd_str = "-"
            high_str = f"{m.ytd_high:.2f}{m.unit}" if m.ytd_high is not None else "-"
            t_macro.add_row(m.label, val_str, ytd_str, high_str, m.latest_date.isoformat())
        out.print(t_macro)

    # 3. 央行持仓（IMF SDMX 3.0）
    if snapshot.central_banks is not None:
        cb = snapshot.central_banks
        t_cb = Table(
            title=f"IMF 已报告央行黄金储备（同批 {cb.same_country_count} 国 · 基准 {cb.base_period}）",
            box=box.SIMPLE,
        )
        t_cb.add_column("项目", style="cyan")
        t_cb.add_column("数值", justify="right")
        t_cb.add_column("说明", style="dim")

        t_cb.add_row(
            f"近 12 个月净购金 ({cb.prev_12m_period}→{cb.base_period})",
            f"{cb.net_12m_tonnes:+,.1f} 吨",
            f"前 12 个月 {cb.prev_net_12m_tonnes:+,.1f} 吨",
        )
        if cb.quarters:
            q_str = "  ".join(f"{q.label} {q.net_tonnes:+,.0f}t" for q in cb.quarters)
            sell_flag = (
                "[bold red]已触发：连续两季净卖出[/bold red]" if cb.two_quarter_net_sell else "[green]未触发[/green]"
            )
            t_cb.add_row(f"分季度净增减（同批 {cb.quarter_country_count} 国）", q_str, f"卖出信号②：{sell_flag}")
        if cb.top_buyers:
            buyers = "  ".join(f"{b.country} {b.change_12m_tonnes:+.1f}t" for b in cb.top_buyers)
            t_cb.add_row("近 12 个月增持前 5", buyers, "")
        if cb.top_sellers:
            sellers = "  ".join(f"{s.country} {s.change_12m_tonnes:+.1f}t" for s in cb.top_sellers)
            t_cb.add_row("近 12 个月减持前 5", sellers, "")
        if cb.china_recent:
            cn_str = "  ".join(
                f"{pt.period} {pt.tonnes:.1f}t" + (f"({pt.mom_tonnes:+.1f})" if pt.mom_tonnes is not None else "")
                for pt in cb.china_recent[-4:]
            )
            t_cb.add_row("中国近 4 期", cn_str, "IMF CHN")
        out.print(t_cb)

    if snapshot.saved_files:
        ConsolePresenter.print_success(f"已保存原始快照 {len(snapshot.saved_files)} 个文件")
    for err in snapshot.errors:
        ConsolePresenter.print_warning(f"通道告警: {err}")
