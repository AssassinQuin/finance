"""Market command - fund search and detail."""

from datetime import date
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from ..core.container import container
from ..core.models import AssetMaster, ETFPremiumHistory
from ..utils.command import run_command
from ..utils.presenter import ConsolePresenter
from .search import _parse_asset_types, _search

app = typer.Typer(help="基金市场", context_settings={"help_option_names": ["-h", "--help"]})

POPULAR_FUNDS = ["510300", "159915", "513100", "513500", "518880"]


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context):
    """基金市场 (默认命令 = 显示热门基金)

    示例:
        fcli market              # 5 只热门指数基金
        fcli market search 沪深 300
        fcli market detail 510300
        fcli market update
    """
    if ctx.invoked_subcommand is not None:
        return
    run_command(_popular(), "获取热门基金失败")


async def _popular() -> None:
    async with container.session():
        with ConsolePresenter.status("获取热门基金..."):
            funds: list[AssetMaster] = []
            for code in POPULAR_FUNDS:
                fund = await container.fund_service.get_by_code(code)
                if fund:
                    funds.append(fund)
        if not funds:
            ConsolePresenter.print_warning("暂无基金数据，使用 'fcli market update' 初始化")
            return
        ConsolePresenter.print_fund_table(funds)


@app.command()
def search(
    query: Annotated[str, typer.Argument(help="搜索关键词 (代码或名称)")],
    type: Annotated[
        list[str] | None,
        typer.Option("--type", "-t", help="资产类型过滤 (STOCK/FUND/INDEX)，可多次指定"),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="返回结果数量")] = 20,
):
    """搜索资产（股票/基金/指数，统一搜索）

    示例:
        fcli market search 沪深300
        fcli market search 600519
        fcli market search 黄金 -t FUND
    """
    asset_types = _parse_asset_types(type)
    results = run_command(_search(query, asset_types, limit), "搜索失败")

    if not results:
        ConsolePresenter.print_warning(f"未找到匹配的资产: {query}")
        return

    ConsolePresenter.print_asset_master_table(results)


@app.command()
def detail(
    code: Annotated[str, typer.Argument(help="基金代码")],
):
    """查看基金详情

    示例:
        fcli market detail 510300
    """
    fund = run_command(_get_fund_detail(code), "查询失败")

    if not fund:
        ConsolePresenter.print_error(f"未找到基金: {code}")
        return

    ConsolePresenter.print_fund_detail(fund)


@app.command()
def premium(
    codes: Annotated[
        list[str] | None,
        typer.Argument(help="ETF 代码，可空格分隔；默认 159659 + 159612"),
    ] = None,
    since: Annotated[str | None, typer.Option("--since", help="开始日期 YYYY-MM-DD，默认今年1月1日")] = None,
):
    """更新并保存 ETF 折溢价历史，并显示当日溢价百分位

    示例:
        fcli market premium
        fcli market premium 159659 159612 --since 2023-10-30   # 回填 3 年
    """
    ConsolePresenter.print_info("正在获取 ETF 折溢价历史...")
    start_date = date.fromisoformat(since) if since else None
    records = run_command(_update_premium_history(codes, start_date), "更新 ETF 折溢价失败")
    saved = bool(container.etf_premium_service.last_save_succeeded)
    _print_premium_table(records, saved=saved)
    selected = codes or ["159659", "159612"]
    stats = run_command(_premium_stats(selected), "统计溢价百分位失败")
    if stats:
        _print_premium_stats(stats)


async def _premium_stats(codes: list[str]) -> dict[str, dict]:
    async with container.session():
        return await container.etf_premium_service.get_percentile_stats(codes)


def _print_premium_stats(stats: dict[str, dict]) -> None:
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


@app.command()
def update(
    type: Annotated[str | None, typer.Option("--type", "-t", help="基金类型 (INDEX/ETF/FUND)")] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="强制更新")] = False,
):
    """更新基金数据

    示例:
        fcli market update
        fcli market update -t ETF
        fcli market update -f
    """
    ConsolePresenter.print_info("正在更新基金数据...")
    count = run_command(_update_fund_data(type, force), "更新失败")

    if count > 0:
        ConsolePresenter.print_success(f"成功更新 {count} 只基金")
    else:
        ConsolePresenter.print_warning("未更新任何基金")


@app.command()
def history(
    since: Annotated[
        str | None,
        typer.Option("--since", help="K 线回填起始日期 YYYY-MM-DD；场外基金默认全史，场内/指数默认 3 年"),
    ] = None,
):
    """回填自选资产历史价格/净值（卖点分析底料；upsert 幂等，可每日增量跑）

    示例:
        fcli market history
        fcli market history --since 2024-01-01
    """
    ConsolePresenter.print_info("正在回填自选资产历史...")
    start = date.fromisoformat(since) if since else None
    result = run_command(_backfill_history(start), "回填历史失败")
    _print_history_summary(result)


async def _backfill_history(since: date | None) -> dict[str, int]:
    async with container.session():
        assets = await container.watchlist_service.list_assets()
        svc = container.asset_history_service
        await svc._store.ensure_schema()
        return await svc.backfill(assets, since=since)


def _print_history_summary(result: dict[str, int]) -> None:
    table = Table(title="自选资产历史回填")
    table.add_column("代码", style="green")
    table.add_column("落库行数", justify="right")

    for code, n in sorted(result.items()):
        marker = "[red]❌[/red]" if n < 0 else "[green]✓[/green]"
        table.add_row(code, f"{marker} {n}")
    Console().print(table)


async def _get_fund_detail(code: str) -> AssetMaster | None:
    async with container.session():
        return await container.fund_service.get_by_code(code)


async def _update_fund_data(type: str | None, force: bool) -> int:
    async with container.session():
        return await container.fund_service.update_fund_data(type, force=force)


async def _update_premium_history(codes: list[str] | None, since: date | None) -> list[ETFPremiumHistory]:
    async with container.session():
        return await container.etf_premium_service.update_history(codes, start_date=since)


def _print_premium_table(records: list[ETFPremiumHistory], *, saved: bool = True) -> None:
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
