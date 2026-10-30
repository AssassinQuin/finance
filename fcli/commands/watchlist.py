import asyncio
import re
from typing import Annotated

import typer
from rich import box
from rich.table import Table

from ..core.code_mapper import code_mapper
from ..core.container import container
from ..core.exceptions import AssetNotFoundError
from ..core.models import Asset, AssetMaster, AssetType, Market, Quote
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
            premium, _fx, _recorded = await asyncio.gather(
                _latest_premiums(assets),
                _annotate_cny(quotes),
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


async def _annotate_cny(quotes: list[Quote]) -> bool:
    """US 资产行情附 CNY 换算价（extra.price_cny，展示层标注）。"""
    us_quotes = [q for q in quotes if q.market == Market.US]
    if not us_quotes:
        return False
    try:
        rate = await container.forex_service.get_rate("USD", "CNY")
    except Exception as e:
        logger.warning(f"fx rate failed: {e}")
        return False
    if not rate:
        return False
    for q in us_quotes:
        q.extra["price_cny"] = round(q.price * rate.rate, 2)
    return True


async def _record_history_snapshot(quotes: list[Quote]) -> int:
    """行情快照落 asset_price_history（卖点分析底料；失败不阻塞展示）。"""
    try:
        return await container.asset_history_service.record_from_quotes(quotes)
    except Exception as e:
        logger.warning(f"history snapshot failed: {e}")
        return 0


# ---------------------------------------------------------------------------
# add（支持模糊搜索）
# ---------------------------------------------------------------------------

# 代码形态启发式：
# - 纯数字 ≤6 位（A股 / 港股 5 位 / 指数）
# - 全大写字母 ≤5（美股 AAPL / TSLA）
# - 含 .SH / .SZ / .HK / .US / .IX 等后缀
_CODE_PATTERN = re.compile(
    r"^(?:"
    r"\d{1,6}"  # 纯数字 ≤6 位
    r"|[A-Z]{1,5}"  # 全大写字母 ≤5
    r"|\d{1,6}\.(?:SH|SZ|HK|US|IX|SS|BJ)"  # 数字 + 后缀
    r"|[A-Z]{1,5}\.(?:HK|US)"  # 字母 + 港美后缀
    r")$"
)


def _looks_like_code(query: str) -> bool:
    """判断 query 是否"像"代码（走精确添加路径），否则走模糊搜索。"""
    return bool(_CODE_PATTERN.match(query.strip().upper()))


@app.command()
def add(
    queries: Annotated[list[str], typer.Argument(help="代码或名称 (支持多个，模糊匹配)")],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="多结果时自动选第一个，不交互")] = False,
):
    """添加自选股（支持模糊搜索）

    示例:
        fcli watchlist add 600519          # 精确代码 (DB 命中直接 add)
        fcli watchlist add 茅台             # 模糊名称搜索
        fcli watchlist add 沪深300           # 同时返回 ETF + INDEX
        fcli watchlist add 茅台 -y          # 自动选第一个
        fcli watchlist add AAPL             # 美股
    """
    run_command(_add_queries(queries, yes), "添加失败")


async def _add_queries(queries: list[str], yes: bool) -> None:
    """根据 query 形态路由：像代码走精确 add，否则走搜索。

    多结果且 ``yes=False`` 时，渲染表格让用户选择索引（输入 q 取消）。
    """
    async with container.session():
        for query in queries:
            await _dispatch_one(query, yes)


async def _dispatch_one(query: str, yes: bool) -> None:
    """处理单个 query：代码走精确路径，名称走搜索路径。"""
    if _looks_like_code(query):
        await _add_by_code(query)
        return
    await _add_by_name(query, yes)


async def _add_by_code(code: str) -> None:
    """精确代码路径。

    - 已知 code（watchlist / DB / 搜索命中）→ add
    - 未知 code → WatchlistService.add_assets 抛 AssetNotFoundError (R12)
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


async def _add_by_name(query: str, yes: bool) -> None:
    """名称搜索路径：search → 0/1/多结果处理。"""
    search_service = container.asset_search_service
    candidates = await search_service.search(query)

    if not candidates:
        ConsolePresenter.print_warning(f"未找到 '{query}'")
        return

    if len(candidates) == 1 or yes:
        picked = candidates[0]
        await _add_master_with_msg(picked)
        return

    # 多结果 + 交互模式：渲染表格让用户选
    picked = _prompt_select(candidates, query)
    if picked is None:
        ConsolePresenter.print_warning("已取消")
        return
    await _add_master_with_msg(picked)


async def _add_master_with_msg(master: AssetMaster) -> None:
    """调 WatchlistService.add_asset_master 加入 watchlist 并打印结果。

    直接复用 service 的转换逻辑（AssetMaster → Asset），保持单一职责。
    """
    added_codes = await container.watchlist_service.add_asset_master(master)
    if added_codes:
        ConsolePresenter.print_success(f"已添加 {master.code} ({master.name})")
    else:
        ConsolePresenter.print_warning(f"{master.code} 已在自选股中")


def _prompt_select(candidates: list[AssetMaster], query: str) -> AssetMaster | None:
    """渲染候选表格 + Prompt 让用户选；输入 q 或非数字或超出范围 → 返回 None。"""
    from rich.prompt import Prompt

    _print_candidates_table(candidates, title=f"搜索 '{query}' 命中 {len(candidates)} 条")
    raw = Prompt.ask(
        "[bold]输入序号选择（q 取消）[/bold]",
        default="1",
        show_default=False,
    )
    if raw is None:
        return None
    raw = raw.strip().lower()
    if raw in ("q", "quit", "exit", ""):
        return None
    try:
        idx = int(raw)
    except ValueError:
        return None
    if idx < 1 or idx > len(candidates):
        return None
    return candidates[idx - 1]


def _print_candidates_table(candidates: list[AssetMaster], title: str) -> None:
    """渲染 AssetMaster 候选列表。"""
    table = Table(box=box.SIMPLE, header_style="bold cyan", title=title)
    table.add_column("#", justify="center", style="dim", width=3)
    table.add_column("代码", justify="left", style="green")
    table.add_column("名称", justify="left")
    table.add_column("市场", justify="center")
    table.add_column("类型", justify="center")

    for i, c in enumerate(candidates, 1):
        market_cn = ConsolePresenter._get_market_display(c.market.value)
        type_cn, _ = ConsolePresenter._get_type_display(c.asset_type.value)
        table.add_row(str(i), c.code, c.name, market_cn, type_cn)
    # ConsolePresenter 共享 console 实例
    from ..utils.base_presenter import console

    console.print(table)


# ---------------------------------------------------------------------------
# 兼容旧测试：保留 _add(codes) -> int（精确代码批量添加入口）
# ---------------------------------------------------------------------------


async def _add(codes: list[str]) -> int:
    """精确代码批量添加（保留向后兼容入口，供现有测试 / 调用方使用）。

    新的 watchlist add 命令走 ``_add_queries``；本函数只处理纯代码列表，
    不走搜索路径，返回成功添加的数量。
    """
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
