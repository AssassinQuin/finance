import asyncio
from typing import Annotated

import typer

from ..core.code_mapper import code_mapper
from ..core.container import container
from ..core.exceptions import AssetNotFoundError
from ..core.models import Asset, AssetType, Quote
from ..utils.command import run_command
from ..utils.logger import get_logger
from ..utils.presenter import ConsolePresenter

logger = get_logger("fcli.watchlist")

app = typer.Typer(help="自选股管理", context_settings={"help_option_names": ["-h", "--help"]})


@app.callback(invoke_without_command=True)
def default(ctx: typer.Context):
    """列出所有自选股 (默认命令 = ls)

    示例:
        fcli watchlist          # = ls
        fcli                    # 根命令查行情
    """
    if ctx.invoked_subcommand is not None:
        return
    run_command(_ls(), "获取列表失败")


def query_quotes(_ctx: typer.Context) -> None:
    """查询自选股行情（供根命令 fcli 调用，非 watchlist 默认行为）"""
    run_command(_query(), "获取行情失败")


async def _query():
    async with container.session():
        with ConsolePresenter.status("获取自选股行情..."):
            assets = await container.watchlist_service.list_assets()
            if not assets:
                ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
                return
            quotes = await container.quote_service.fetch_all(assets)
            premium, _recorded = await asyncio.gather(
                _latest_premiums(assets),
                _record_history_snapshot(quotes),
            )
            cumret = await _cumulative_returns(assets, quotes)
    ConsolePresenter.print_quote_table(quotes, premium=premium, cumret=cumret)


async def _latest_premiums(assets: list[Asset]) -> dict[str, float]:
    """场内 ETF 的最新折溢价率（etf_premium_history 表现成数据）。"""
    codes = [a.code for a in assets if a.type == AssetType.FUND and code_mapper.is_likely_listed(a.code)]
    if not codes:
        return {}
    try:
        records = await container.etf_premium_service.get_latest(codes)
        return {r.etf_code: r.premium_rate for r in records}
    except Exception as e:  # 增强列失败不阻塞主行情
        logger.warning(f"premium lookup failed: {e}")
        return {}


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
    cache = container.cache
    key = f"cumbase:{asset.code}"
    hit = await cache.async_get(key)
    if hit:
        return float(hit["nav"])
    try:
        history = await container.fund_nav_source.fetch_nav_history(asset)
    except Exception as e:
        logger.warning(f"nav history failed for {asset.code}: {e}")
        return None
    if not history:
        return None
    target = asset.added_at.date() if asset.added_at else None
    prior = [p for p in history if target and p.date <= target] or history[:1]
    base = prior[-1]
    await cache.async_set(key, {"nav": base.nav, "date": str(base.date)}, 30 * 86400)
    return base.nav


async def _record_history_snapshot(quotes: list[Quote]) -> int:
    """行情快照落 asset_price_history（卖点分析底料；失败不阻塞展示）。"""
    try:
        return await container.asset_history_service.record_from_quotes(quotes)
    except Exception as e:
        logger.warning(f"history snapshot failed: {e}")
        return 0


# ---------------------------------------------------------------------------
# add（纯代码）
# ---------------------------------------------------------------------------


@app.command()
def add(
    codes: Annotated[list[str], typer.Argument(help="资产代码 (支持多个)")],
):
    """添加自选股（纯代码；名称搜索已随 assets 主数据链移除）

    示例:
        fcli watchlist add 600519 000858
        fcli watchlist add 513100 AAPL
    """
    run_command(_add_queries(codes), "添加失败")


async def _add_queries(codes: list[str]) -> None:
    async with container.session():
        for code in codes:
            await _add_by_code(code)


async def _add_by_code(code: str) -> None:
    """精确代码路径。

    - 探针命中（基金）/已知形态 → add
    - 未知代码 → WatchlistService.add_assets 抛 AssetNotFoundError (R12)
    """
    try:
        count = await container.watchlist_service.add_assets([code])
    except AssetNotFoundError as e:
        ConsolePresenter.print_error(str(e))
        return
    if count > 0:
        ConsolePresenter.print_success(f"已添加 {code}")
    else:
        ConsolePresenter.print_warning(f"{code} 已在自选股中")


# ---------------------------------------------------------------------------
# 兼容旧测试：保留 _add(codes) -> int（精确代码批量添加入口）
# ---------------------------------------------------------------------------


async def _add(codes: list[str]) -> int:
    """精确代码批量添加（保留向后兼容入口，供现有测试 / 调用方使用）。"""
    return await container.watchlist_service.add_assets(codes)


# ---------------------------------------------------------------------------
# 其他命令（不变）
# ---------------------------------------------------------------------------


@app.command()
def rm(
    codes: Annotated[list[str], typer.Argument(help="股票代码 (支持多个)")],
):
    """删除自选股

    支持同时删除多个代码。

    示例:
        fcli watchlist rm 600519
        fcli watchlist rm 600519 000858
    """
    count = run_command(_rm(codes), "删除失败")
    ConsolePresenter.print_success(f"已删除 {count} 个自选")


async def _rm(codes: list[str]) -> int:
    async with container.session():
        with ConsolePresenter.status("删除自选股..."):
            count = await container.watchlist_service.remove_assets(codes)
        return count


@app.command()
def ls():
    """列出所有自选股

    示例:
        fcli watchlist ls
    """
    run_command(_ls(), "获取列表失败")


async def _ls():
    async with container.session():
        with ConsolePresenter.status("获取自选股列表..."):
            assets = await container.watchlist_service.list_assets()
        ConsolePresenter.print_asset_table(assets)


@app.command()
def clear():
    """清空所有自选股

    示例:
        fcli watchlist clear
    """
    count = run_command(_clear(), "清空失败")
    if count > 0:
        ConsolePresenter.print_success(f"已清空 {count} 个自选")
    else:
        ConsolePresenter.print_warning("自选股列表为空")


async def _clear() -> int:
    async with container.session():
        with ConsolePresenter.status("清空自选股..."):
            count = await container.watchlist_service.clear_all()
        return count
