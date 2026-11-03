"""FCLI 命令入口：默认行情 / watchlist / premium（v6 三命令面）."""

import asyncio
from datetime import date
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from fcli import db
from fcli.cache import file_cache
from fcli.codemap import code_mapper
from fcli.exceptions import AssetNotFoundError
from fcli.history import history_service
from fcli.logger import get_logger
from fcli.models import Asset, AssetType, Quote
from fcli.premium import default_codes, premium_service
from fcli.quotes import quote_service
from fcli.render import ConsolePresenter, run_command
from fcli.watchlist import watchlist_service

logger = get_logger("fcli.cli")

app = typer.Typer(
    name="fcli",
    help="FCLI - 自选行情/折溢价 小工具",
    add_completion=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback(invoke_without_command=True)
def _default(ctx: typer.Context):
    """默认行为：查询自选行情"""
    if ctx.invoked_subcommand is not None:
        return
    run_command(_query(), "获取行情失败")


# ---------------------------------------------------------------------------
# 行情（根命令）
# ---------------------------------------------------------------------------


async def _query():
    with ConsolePresenter.status("获取自选股行情..."):
        assets = await watchlist_service.list_assets()
        if not assets:
            ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
            return
        quotes = await quote_service.fetch_all(assets)
        async with db.session():
            premium, _recorded = await asyncio.gather(
                _latest_premiums(assets),
                _record_history_snapshot(quotes),
            )
        await _auto_refresh(assets)
        async with db.session():
            pct = await _percentile_rows(assets)
        cumret = await _cumulative_returns(assets, quotes)
    ConsolePresenter.print_quote_table(quotes, premium=premium, cumret=cumret, pct=pct)


async def _latest_premiums(assets: list[Asset]) -> dict[str, float]:
    """场内 ETF 的最新折溢价率（etf_premium_history 表现成数据）。"""
    codes = [a.code for a in assets if a.type == AssetType.FUND and code_mapper.is_likely_listed(a.code)]
    if not codes:
        return {}
    try:
        records = await premium_service.get_latest(codes)
        return {r.etf_code: r.premium_rate for r in records}
    except Exception as e:  # 增强列失败不阻塞主行情
        logger.warning(f"premium lookup failed: {e}")
        return {}


async def _auto_refresh(assets: list[Asset]) -> None:
    """fin 一条命令的全量自愈：watchlist ETF 溢价 5 年更新 + 全资产 5 年价格回填。

    全部 upsert 幂等（重复跑只补新日期）；单步失败 warning 不阻塞行情（R12）。
    """
    from datetime import date as _date

    five_years_ago = _date.today().replace(year=_date.today().year - 5)
    etf_codes = [a.code for a in assets if a.type == AssetType.FUND and code_mapper.is_likely_listed(a.code)]
    try:
        if etf_codes:
            async with db.session():
                await premium_service.update_history(etf_codes, start_date=five_years_ago)
    except Exception as e:
        logger.warning(f"auto premium refresh failed: {e}")
    try:
        async with db.session():
            await history_service.backfill(assets, since=five_years_ago)
    except Exception as e:
        logger.warning(f"auto history backfill failed: {e}")


async def _percentile_rows(assets: list[Asset]) -> dict[str, dict[str, float | None]]:
    """每只资产的三窗口百分位（今年/近3年/近5年，CDF 语义）。

    场内 ETF 用溢价率序列，其余资产用价格/净值序列——"当前在历史的位置"。
    """
    from datetime import date as _date

    from fcli.premium import percentile_rank

    today = _date.today()
    ytd = _date(today.year, 1, 1)
    three_year = _date(today.year - 3, today.month, today.day)
    five_year = _date(today.year - 5, today.month, today.day)

    windows = {"ytd": ytd, "three_year": three_year, "five_year": five_year}
    out: dict[str, dict[str, float | None]] = {}
    for asset in assets:
        if asset.type == AssetType.FUND and code_mapper.is_likely_listed(asset.code):
            recs = await premium_service._store.get_history([asset.code], limit=20000)
            series = [(r.trade_date, r.premium_rate) for r in recs]
        else:
            points = await history_service._store.get_history(asset.code)
            series = [(p.trade_date, p.price) for p in points]
        if not series:
            continue
        latest_d, latest_v = max(series, key=lambda t: t[0])
        out[asset.code] = {
            name: percentile_rank(latest_v, [v for d, v in series if d >= start]) for name, start in windows.items()
        }
    return out


async def _record_history_snapshot(quotes: list[Quote]) -> int:
    """行情快照落 asset_price_history（卖点分析底料；失败不阻塞展示）。"""
    try:
        return await history_service.record_from_quotes(quotes)
    except Exception as e:
        logger.warning(f"history snapshot failed: {e}")
        return 0


async def _cumulative_returns(assets: list[Asset], quotes: list[Quote]) -> dict[str, float]:
    """场外基金自添加以来累计收益（当前价 vs added_at 当日/之前最近净值）。"""
    by_code = {q.code: q for q in quotes}
    out: dict[str, float] = {}
    for asset in assets:
        if asset.type != AssetType.FUND or code_mapper.is_likely_listed(asset.code):
            continue  # 场内无历史价源，暂不计算
        quote = by_code.get(asset.code)
        if not quote or quote.price <= 0:
            continue
        base = await _base_nav_cached(asset)
        if base and base > 0:
            out[asset.code] = (quote.price / base - 1) * 100
    return out


async def _base_nav_cached(asset: Asset) -> float | None:
    """added_at 基准净值（FileCache 30 天——added_at 固定，基准不变）。"""
    key = f"cumbase:{asset.code}"
    hit = await file_cache.async_get(key)
    if hit:
        return float(hit["nav"])
    try:
        history = await premium_service._scraper._fund_nav_source.fetch_nav_history(asset)
    except Exception as e:
        logger.warning(f"nav history failed for {asset.code}: {e}")
        return None
    if not history:
        return None
    target = asset.added_at.date() if asset.added_at else None
    prior = [p for p in history if target and p.date <= target] or history[:1]
    base = prior[-1]
    await file_cache.async_set(key, {"nav": base.nav, "date": str(base.date)}, 30 * 86400)
    return base.nav


# ---------------------------------------------------------------------------
# watchlist 组
# ---------------------------------------------------------------------------

watchlist_app = typer.Typer(help="自选管理 (add/rm/ls/clear)", context_settings={"help_option_names": ["-h", "--help"]})


@watchlist_app.callback(invoke_without_command=True)
def _wl_default(ctx: typer.Context):
    """默认命令 = ls"""
    if ctx.invoked_subcommand is not None:
        return
    run_command(_ls(), "获取列表失败")


@watchlist_app.command()
def add(
    codes: Annotated[list[str], typer.Argument(help="资产代码 (支持多个)")],
):
    """添加自选（纯代码）

    示例:
        fcli watchlist add 600519 000858
        fcli watchlist add 513100 AAPL
    """
    run_command(_add_queries(codes), "添加失败")


async def _add_queries(codes: list[str]) -> None:
    for code in codes:
        await _add_by_code(code)


async def _add(codes: list[str]) -> int:
    """精确代码批量添加（兼容入口，测试用）。"""
    return await watchlist_service.add_assets(codes)


async def _add_by_code(code: str) -> None:
    """精确代码路径（探针补全基金 type/name；新代码自动回填历史，失败不阻塞）。"""
    try:
        count = await watchlist_service.add_assets([code])
    except AssetNotFoundError as e:
        ConsolePresenter.print_error(str(e))
        return
    if count > 0:
        ConsolePresenter.print_success(f"已添加 {code}")
        await _backfill_after_add(code)
    else:
        ConsolePresenter.print_warning(f"{code} 已在自选股中")


async def _backfill_after_add(code: str) -> None:
    """新代码加入后回填历史价格/净值（R12：失败 warning，不影响 add 成功）。"""
    try:
        assets = [a for a in await watchlist_service.list_assets() if a.code == code.upper()]
        if assets:
            async with db.session():
                result = await history_service.backfill(assets)
            n = result.get(code.upper(), 0)
            if n and n > 0:
                ConsolePresenter.print_info(f"已回填 {code} 历史 {n} 条")
            elif n == -1:
                logger.warning(f"backfill failed for {code}")
    except Exception as e:
        logger.warning(f"backfill after add failed for {code}: {e}")


@watchlist_app.command()
def rm(
    codes: Annotated[list[str], typer.Argument(help="资产代码 (支持多个)")],
):
    """删除自选

    示例:
        fcli watchlist rm 600519
        fcli watchlist rm 600519 000858
    """
    count = run_command(_rm(codes), "删除失败")
    ConsolePresenter.print_success(f"已删除 {count} 个自选")


async def _rm(codes: list[str]) -> int:
    with ConsolePresenter.status("删除自选股..."):
        return await watchlist_service.remove_assets(codes)


@watchlist_app.command()
def ls():
    """列出所有自选

    示例:
        fcli watchlist ls
    """
    run_command(_ls(), "获取列表失败")


async def _ls():
    with ConsolePresenter.status("获取自选股列表..."):
        assets = await watchlist_service.list_assets()
    ConsolePresenter.print_asset_table(assets)


@watchlist_app.command()
def clear():
    """清空所有自选

    示例:
        fcli watchlist clear
    """
    count = run_command(_clear(), "清空失败")
    if count > 0:
        ConsolePresenter.print_success(f"已清空 {count} 个自选")
    else:
        ConsolePresenter.print_warning("自选股列表为空")


async def _clear() -> int:
    with ConsolePresenter.status("清空自选股..."):
        return await watchlist_service.clear_all()


app.add_typer(watchlist_app, name="watchlist")


# ---------------------------------------------------------------------------
# premium（顶层命令）
# ---------------------------------------------------------------------------


@app.command()
def premium(
    codes: Annotated[
        list[str] | None,
        typer.Argument(help="ETF 代码，可空格分隔；默认 = watchlist 中的 ETF"),
    ] = None,
    since: Annotated[str | None, typer.Option("--since", help="开始日期 YYYY-MM-DD，默认今年1月1日")] = None,
):
    """更新并保存 ETF 折溢价历史，并显示当日溢价百分位

    示例:
        fcli premium
        fcli premium 159659 159612 --since 2023-10-30   # 回填 3 年
    """
    start_date = date.fromisoformat(since) if since else None
    selected = codes or run_command(default_codes(), "读取自选 ETF 失败")
    if not selected:
        ConsolePresenter.print_warning("watchlist 中没有 ETF：请显式传代码，或先 fcli watchlist add <ETF代码>")
        return
    ConsolePresenter.print_info("正在获取 ETF 折溢价历史...")
    records = run_command(_update_premium_history(selected, start_date), "更新 ETF 折溢价失败")
    saved = premium_service.last_save_succeeded
    _print_premium_table(records, saved=saved)
    stats = run_command(_premium_stats(selected), "统计溢价百分位失败")
    if stats:
        _print_premium_stats(stats)


async def _update_premium_history(codes: list[str] | None, since: date | None):
    async with db.session():
        return await premium_service.update_history(codes, start_date=since)


async def _premium_stats(codes: list[str]):
    async with db.session():
        return await premium_service.get_percentile_stats(codes)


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


def _print_premium_table(records, *, saved: bool = True) -> None:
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


if __name__ == "__main__":
    app()
