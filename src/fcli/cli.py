"""FCLI 命令入口：默认行情 / watchlist / premium / gold."""

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import typer

from fcli import db, render
from fcli.cache import file_cache
from fcli.codemap import code_mapper
from fcli.config import config
from fcli.exceptions import AssetNotFoundError
from fcli.gold import GoldSnapshot, gold_service
from fcli.history import history_service
from fcli.http import http_client
from fcli.logger import get_logger
from fcli.models import Asset, AssetType, Quote
from fcli.premium import default_codes, premium_service
from fcli.quotes import quote_service
from fcli.render import ConsolePresenter, run_command
from fcli.times import utcnow, years_ago
from fcli.watchlist import watchlist_service

logger = get_logger("fcli.cli")

app = typer.Typer(
    name="fcli",
    help="FCLI - 自选行情/折溢价/信号 小工具",
    add_completion=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


@app.callback(invoke_without_command=True)
def _default(
    ctx: typer.Context,
    refresh: Annotated[
        bool, typer.Option("--refresh", help="强制刷新国债、估值、ETF 溢价与历史净值（历史全量重拉 5 年）")
    ] = False,
) -> None:
    """默认行为：查询自选行情"""
    if ctx.invoked_subcommand is not None:
        return
    run_command(_query(force=refresh), "获取行情失败")


# ---------------------------------------------------------------------------
# 行情（根命令）
# ---------------------------------------------------------------------------


async def _query(*, force: bool = False) -> None:
    """默认 fin：按需同步低频数据（TTL 门控）+ 简洁信号表（代码/名称/现价/涨跌/信号/建议）。"""
    with ConsolePresenter.status("更新自选数据..."):
        assets = await watchlist_service.list_assets()
        if not assets:
            ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
            return
        quotes = await quote_service.fetch_all(assets)
        async with db.session():
            await _record_history_snapshot(quotes)
            report = await _sync_if_stale(assets, force=force)
            premium, pct = await asyncio.gather(_latest_premiums(assets), _percentile_rows(assets))
            trends = {a.code: await _trend(a) for a in assets}
            cn10 = await _cn10y_percentile()
            valuations = await _equity_valuations()
        rows = _build_signal_rows(assets, quotes, premium, pct, trends, valuations, cn10)
    ConsolePresenter.print_compact_signal_table(rows)
    ConsolePresenter.print_info(_format_sync_summary(report))


async def _latest_premiums(assets: list[Asset]) -> dict[str, float]:
    """场内 ETF 的最新折溢价率（etf_premium_history 表现成数据）。"""
    codes = [a.code for a in assets if a.type == AssetType.FUND and _is_etf_asset(a)]
    if not codes:
        return {}
    try:
        records = await premium_service.get_latest(codes)
        return {r.etf_code: r.premium_rate for r in records}
    except Exception as e:  # 增强列失败不阻塞主行情
        logger.warning(f"premium lookup failed: {e}")
        return {}


# ---------------------------------------------------------------------------
# 低频数据同步门控（溢价+净值历史 / 国债 / 估值）
# 时间戳存 SQLite 而非 FileCache：cli 的 file_cache 与 quotes 的 FileCache() 是同一文件的两个实例，
# 互相整文件覆盖——放 FileCache 会让每次同步都打掉行情缓存。
# ---------------------------------------------------------------------------

_SYNC_HISTORY, _SYNC_TREASURY, _SYNC_VALUATION = "history", "treasury", "valuation"
_SYNC_LABELS = {_SYNC_TREASURY: "国债", _SYNC_VALUATION: "估值", _SYNC_HISTORY: "溢价+净值历史"}
_CN_TZ = ZoneInfo("Asia/Shanghai")


@dataclass
class _SyncReport:
    """一次门控的结果：成功的类别文案、失败的（类别, 原因）、三类里最早的同步时间（naive UTC）。"""

    synced: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    earliest_synced_at: datetime | None = None


async def _load_sync_state() -> dict[str, tuple[datetime, str]]:
    """sync_state 全表：key → (synced_at, scope)。时间戳解析不了的条目视为未同步（R12 留痕）。"""
    state: dict[str, tuple[datetime, str]] = {}
    for row in await db.fetch_all("SELECT key, synced_at, scope FROM sync_state"):
        try:
            state[row["key"]] = (datetime.fromisoformat(row["synced_at"]), row["scope"] or "")
        except (TypeError, ValueError) as e:
            logger.warning(f"ignoring corrupt sync_state entry {row['key']!r}: {e}")
    return state


def _sync_due(
    state: dict[str, tuple[datetime, str]],
    key: str,
    now: datetime,
    *,
    force: bool,
    codes: set[str] | None = None,
) -> bool:
    """是否需要同步：--refresh / 从未成功 / 超过 TTL /（仅 history）自选里有上次没覆盖到的代码。"""
    if force or key not in state:
        return True
    synced_at, scope = state[key]
    if codes and not codes.issubset({c for c in scope.split(",") if c}):
        return True
    return now - synced_at >= timedelta(seconds=config.sync_ttl)


async def _mark_synced(key: str, *, scope: str = "") -> datetime:
    """盖时间戳（naive UTC ISO）并返回写入的时间。"""
    ts = utcnow()
    await db.execute(
        "INSERT OR REPLACE INTO sync_state (key, synced_at, scope) VALUES (?, ?, ?)",
        key,
        ts.isoformat(),
        scope,
    )
    return ts


async def _sync_history(assets: list[Asset], *, full: bool = False) -> int:
    """溢价 + 价格/净值历史同步；有任何失败即抛，由门控统一记为失败。

    full=True 全量重拉 5 年，否则按代码增量。
    """
    failures = await _auto_refresh(assets, full=full)
    if failures:
        raise RuntimeError("、".join(failures))
    return len(assets)


async def _sync_if_stale(assets: list[Asset], *, force: bool = False) -> _SyncReport:
    """低频数据的 TTL 门控：只同步需要的类，整类成功才盖时间戳。

    顺序：溢价+净值历史 → 国债 → 估值。失败不盖章（下次重试），原因进 report.failed（R12）。
    """
    now = utcnow()
    codes = {a.code for a in assets}
    state = await _load_sync_state()
    report = _SyncReport()
    done: dict[str, str] = {}

    async def run(key: str, coro: Coroutine[Any, Any, int], ok_text: str, *, scope: str = "") -> None:
        """跑一步同步：整步成功才盖时间戳；任何异常不盖章、记为失败。"""
        try:
            n = await coro
            ts = await _mark_synced(key, scope=scope)
        except Exception as e:
            logger.warning(f"sync failed for {key}: {e}")
            report.failed.append((_SYNC_LABELS[key], str(e)))
            return
        state[key] = (ts, scope)
        done[key] = ok_text.format(n=n)

    if _sync_due(state, _SYNC_HISTORY, now, force=force, codes=codes):
        await run(
            _SYNC_HISTORY,
            _sync_history(assets, full=force),
            _SYNC_LABELS[_SYNC_HISTORY],
            scope=",".join(sorted(codes)),
        )
    if _sync_due(state, _SYNC_TREASURY, now, force=force):
        await run(_SYNC_TREASURY, _auto_rates(), "国债 {n} 条")
    if _sync_due(state, _SYNC_VALUATION, now, force=force):
        await run(_SYNC_VALUATION, _auto_valuations(), "估值 {n} 条")

    report.synced = [done[k] for k in (_SYNC_TREASURY, _SYNC_VALUATION, _SYNC_HISTORY) if k in done]
    report.earliest_synced_at = min(ts for ts, _scope in state.values()) if state else None
    return report


def _format_sync_summary(report: _SyncReport) -> str:
    """汇总行：读本地库 / 已同步 / 失败（沿用本地数据，下次重试）。"""
    ttl = config.sync_ttl
    if ttl >= 3600 and ttl % 3600 == 0:
        ttl_text = f"{ttl // 3600} 小时"
    elif ttl >= 60 and ttl % 60 == 0:
        ttl_text = f"{ttl // 60} 分钟"
    else:
        ttl_text = f"{ttl} 秒"
    if not report.synced and not report.failed:
        ts = report.earliest_synced_at
        ts_text = "未知" if ts is None else ts.replace(tzinfo=timezone.utc).astimezone(_CN_TZ).strftime("%m-%d %H:%M")
        return f"读本地库 · 上次同步 {ts_text}（{ttl_text}内不重拉；fin --refresh 强制更新）"
    failed_text = f"失败：{'、'.join(f'{k}（{r}）' for k, r in report.failed)}→ 沿用本地数据，下次重试"
    if report.synced and report.failed:
        return f"已同步：{'、'.join(report.synced)}；{failed_text}"
    if report.failed:
        return failed_text
    return f"已同步：{'、'.join(report.synced)}"


async def _auto_rates() -> int:
    """同步国债收益率历史（2Y/5Y/10Y/30Y）；失败抛错，由同步门控写进汇总行。

    增量翻页：库非空时翻到某页最旧日期 ≤ 库内最新日期为止（通常 1 页）；库空则翻到空页。
    """
    newest = await db.fetch_one("SELECT MAX(trade_date) AS max_date FROM treasury_yield_history")
    max_existing = newest["max_date"] if newest else None
    rows: list[dict] = []
    for page in range(1, 10):
        params = dict(_RATES_PARAMS, pageNumber=str(page))
        data = await http_client.fetch(_RATES_URL, params=params)
        if not isinstance(data, dict):
            raise RuntimeError("国债接口无响应")
        batch = (data.get("result") or {}).get("data") or []
        if not batch:
            break
        rows.extend(batch)
        page_dates = [str(r.get("SOLAR_DATE"))[:10] for r in batch if r.get("SOLAR_DATE")]
        if max_existing and page_dates and min(page_dates) <= max_existing:
            break
    values = []
    for row in rows:
        d = row.get("SOLAR_DATE")
        if not d:
            continue
        values.append(
            (
                date.fromisoformat(str(d)[:10]).isoformat(),
                row.get("EMM00588704"),
                row.get("EMM00166462"),
                row.get("EMM00166466"),
                row.get("EMM00166469"),
            )
        )
    if not values:
        raise RuntimeError("国债接口无数据")
    return await db.execute_many(
        """
        INSERT OR REPLACE INTO treasury_yield_history (trade_date, y2, y5, y10, y30)
        VALUES (?, ?, ?, ?, ?)
        """,
        values,
    )


async def _auto_valuations() -> int:
    """同步指数估值（PE/PB/分位/股息率）；失败抛错，由同步门控写进汇总行。"""
    data = await http_client.fetch(
        "https://danjuanfunds.com/djapi/index_eva/dj",
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://danjuanfunds.com/"},
    )
    if not isinstance(data, dict):
        raise RuntimeError("蛋卷接口无响应")
    items = (data.get("data") or {}).get("items") or []
    if not items:
        raise RuntimeError("蛋卷接口无响应")
    today = date.today().isoformat()
    values = []
    for it in items:
        values.append(
            (
                it.get("index_code", ""),
                today,
                it.get("pe") or None,
                it.get("pb") or None,
                (it.get("pe_percentile") or 0) * 100,
                (it.get("pb_percentile") or 0) * 100,
                (it.get("yeild") or 0) * 100,
            )
        )
    return await db.execute_many(
        """
        INSERT OR REPLACE INTO index_valuation_history
            (index_code, trade_date, pe, pb, pe_percentile, pb_percentile, dividend_yield)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        values,
    )


async def _auto_refresh(assets: list[Asset], *, full: bool = False) -> list[str]:
    """fin 一条命令的历史自愈：watchlist ETF 溢价 + 全资产价格/净值历史。

    默认按代码增量（从本地库该代码最新一条权威数据那天起补，库里没有的回填 5 年）；
    full=True 全量重拉 5 年（fin --refresh 的修复路径）。
    全部 upsert 幂等（重复跑只补新日期）。返回失败说明（空 = 全部成功）；
    单步失败不抛（R12：由同步门控写进汇总行，行情照常展示）。
    """
    five_years_ago = years_ago(date.today(), 5)
    etf_codes = [a.code for a in assets if a.type == AssetType.FUND and _is_etf_asset(a)]
    failures: list[str] = []
    if etf_codes:
        try:
            records = await premium_service.update_history(etf_codes, start_date=five_years_ago, incremental=not full)
            fetched = {r.etf_code for r in records}
            missing = [c for c in etf_codes if c not in fetched]
            if missing:
                failures.append(f"溢价缺失({','.join(missing)})")
            if records and not premium_service.last_save_succeeded:
                failures.append("溢价入库不完整")
        except Exception as e:
            failures.append(f"溢价({e})")
    try:
        backfilled = await history_service.backfill(assets, since=five_years_ago, incremental=not full)
        failed_codes = [c for c, n in backfilled.items() if n == -1]
        if failed_codes:
            failures.append(f"回填失败({','.join(failed_codes)})")
    except Exception as e:
        failures.append(f"回填({e})")
    return failures


async def _percentile_rows(assets: list[Asset]) -> dict[str, dict[str, float | None]]:
    """每只资产的三窗口百分位（今年/近3年/近5年，CDF 语义）。

    场内 ETF 用溢价率序列，其余资产用价格/净值序列——"当前在历史的位置"。
    """
    from datetime import date as _date

    from fcli.premium import percentile_rank
    from fcli.times import years_ago

    today = _date.today()
    ytd = _date(today.year, 1, 1)
    one_year = years_ago(today, 1)
    three_year = years_ago(today, 3)
    five_year = years_ago(today, 5)

    windows = {"ytd": ytd, "one_year": one_year, "three_year": three_year, "five_year": five_year}
    out: dict[str, dict[str, float | None]] = {}
    for asset in assets:
        if asset.type == AssetType.FUND and _is_etf_asset(asset):
            recs = await premium_service.get_series(asset.code)
            series = [(r.trade_date, r.premium_rate) for r in recs]
        else:
            points = await history_service.get_series(asset.code)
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
        history = await premium_service.nav_source.fetch_nav_history(asset)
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
# signal（顶层命令：1年分位 + 安全值 + 加仓建议）
# ---------------------------------------------------------------------------


@app.command()
def signal():
    """自选信号：1年分位 + 安全值 + 加仓/持有/减仓建议

    示例:
        fcli signal
    """
    run_command(_signal(), "生成信号失败")


VALUATION_MAP = {
    "008163": "CSIH30269",  # 标普红利低波50 用中证红利低波做代理
    "012708": "CSIH30269",  # 东证红利低波 用中证红利低波做代理
    "007605": "CSI930740",  # 300红利低波
    "110020": "SH000300",  # 沪深300
}


async def _equity_valuations() -> dict[str, dict]:
    """指数估值：读 index_valuation_history 最新一期（键 = index_code，pe_pct 为 0-100）。"""
    rows = await db.fetch_all(
        """
        SELECT index_code, pe_percentile FROM index_valuation_history
        WHERE trade_date = (SELECT MAX(trade_date) FROM index_valuation_history)
        """
    )
    return {
        r["index_code"]: {"pe_pct": float(r["pe_percentile"]) if r["pe_percentile"] is not None else 0.0}
        for r in rows
        if r["index_code"]
    }


async def _trend(asset: Asset) -> bool | None:
    """价格/净值是否在 200 日均线上方；数据不足返回 None。"""
    try:
        points = await history_service.get_series(asset.code)
        if len(points) < 30:
            return None
        recent = points[-200:]
        prices = [p.price for p in recent if p.price > 0]
        if len(prices) < 30:
            return None
        return prices[-1] > (sum(prices) / len(prices))
    except Exception as e:
        logger.warning(f"trend calc failed for {asset.code}: {e}")
        return None


def _signal_rule_equity(pe_pct: float | None, trend: bool | None) -> tuple[str, str]:
    """股票基金：PE 分位 + 200 日趋势 → 建议。"""
    if pe_pct is None:
        return ("按计划定投", "无估值数据")
    if trend is False:
        return ("不加仓", f"PE{pe_pct:.0f}%↓")
    if pe_pct < 30:
        return ("可加仓", f"PE{pe_pct:.0f}%↑")
    if pe_pct < 50:
        return ("可买", f"PE{pe_pct:.0f}%↑")
    if pe_pct < 70:
        return ("按计划定投", f"PE{pe_pct:.0f}%↑")
    if pe_pct < 90:
        return ("不加量", f"PE{pe_pct:.0f}%↑")
    return ("暂停新增", f"PE{pe_pct:.0f}%↑")


def _signal_rule_gold(trend: bool | None) -> tuple[str, str]:
    """黄金：固定 10% + 趋势；不追高。"""
    if trend is False:
        return ("按计划定投", "趋势↓")
    return ("按计划定投", "趋势↑")


def _build_signal_rows(
    assets: list[Asset],
    quotes: list[Quote],
    premium: dict[str, float],
    pct: dict[str, dict[str, float | None]],
    trends: dict[str, bool | None],
    valuations: dict[str, dict],
    cn10: dict | None,
) -> list[dict]:
    """把行情/溢价/分位/趋势/估值/10Y 合成信号行。"""
    by_code = {q.code: q for q in quotes}
    rows: list[dict] = []
    for asset in assets:
        quote = by_code.get(asset.code)
        cat = _asset_category(asset)
        p = pct.get(asset.code, {}).get("one_year")
        prem = premium.get(asset.code)
        trend = None
        if cat == "ETF":
            advice, reason = _signal_rule_etf(p, prem)
            p_display = p
            safety = (100 - p) if p is not None else None
        elif cat == "BOND":
            advice, reason = _signal_rule_bond(cn10)
            p_display = cn10["pct_1y"] if cn10 else None
            safety = cn10["pct_1y"] if cn10 else None
        elif cat == "GOLD":
            trend = trends.get(asset.code)
            advice, reason = _signal_rule_gold(trend)
            p_display = None
            safety = None
        else:
            trend = trends.get(asset.code)
            key = VALUATION_MAP.get(asset.code)
            item = valuations.get(key) if key else None
            pe_pct = item["pe_pct"] if item and item["pe_pct"] > 0 else None
            advice, reason = _signal_rule_equity(pe_pct, trend)
            p_display = pe_pct
            safety = (100 - pe_pct) if pe_pct is not None else None
        rows.append(
            {
                "code": asset.code,
                "name": asset.name,
                "type": cat,
                "price": f"{quote.price:.2f}" if quote else "-",
                "change": f"{quote.change_percent:+.2f}%" if quote else "-",
                "value": f"{prem:+.2f}%" if cat == "ETF" and prem is not None else ("-"),
                "pct": p_display,
                "safety": safety,
                "advice": advice,
                "reason": reason,
                "trend": trend,
                "change_pct": quote.change_percent if quote else None,
            }
        )
    # 按今日涨跌降序；没有行情的（None）排最后，涨跌相同保持自选顺序
    rows.sort(
        key=lambda r: (r["change_pct"] is not None, r["change_pct"] if r["change_pct"] is not None else float("-inf")),
        reverse=True,
    )
    return rows


async def _signal() -> None:
    """自选信号表：ETF 看溢价；债券看 10Y；股票看 PE+趋势；黄金看趋势。"""
    with ConsolePresenter.status("生成自选信号..."):
        assets = await watchlist_service.list_assets()
        if not assets:
            ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
            return
        quotes = await quote_service.fetch_all(assets)
        async with db.session():
            report = await _sync_if_stale(assets, force=False)
            premium, pct = await asyncio.gather(_latest_premiums(assets), _percentile_rows(assets))
            trends = {a.code: await _trend(a) for a in assets}
            cn10 = await _cn10y_percentile()
            valuations = await _equity_valuations()
        rows = _build_signal_rows(assets, quotes, premium, pct, trends, valuations, cn10)
    ConsolePresenter.print_signal_table(rows)
    ConsolePresenter.print_info("分位%：ETF=溢价1年分位；股票=PE分位；债券=10Y 1年分位；黄金=—。")
    ConsolePresenter.print_info("不加量=基础定投继续、只是不加速；暂停新增=停止新钱。")
    ConsolePresenter.print_info("ETF 看绝对溢价：<3% 加仓、3-8% 可买、8-12% 持有、>12% 暂停。")
    ConsolePresenter.print_info(_format_sync_summary(report))


def _is_etf_asset(asset: Asset) -> bool:
    """只把 15/51/56/58 开头的场内代码算作 ETF；联接基金（名称含 ETF 但代码是 00/01）不算。"""
    return asset.code.startswith(("15", "51", "56", "58"))


def _asset_category(asset: Asset) -> str:
    """ETF / BOND / GOLD / EQUITY 四类，决定信号口径。"""
    if _is_etf_asset(asset):
        return "ETF"
    name = asset.name
    if any(k in name for k in ("债", "中债", "政金债", "短债", "增利", "纯债")):
        return "BOND"
    if "黄金" in name or "金" in name:
        return "GOLD"
    return "EQUITY"


async def _cn10y_percentile() -> dict | None:
    """中国 10Y 国债收益率 + 1年/3年分位（债券基金信号口径）；读 treasury_yield_history 本地库。"""
    from fcli.premium import percentile_rank

    rows = await db.fetch_all(
        "SELECT trade_date, y10 FROM treasury_yield_history WHERE y10 IS NOT NULL ORDER BY trade_date"
    )
    series: list[tuple[date, float]] = [(date.fromisoformat(str(r["trade_date"])[:10]), float(r["y10"])) for r in rows]
    if not series:
        return None
    latest_d, latest_y = series[-1]
    today = date.today()
    one_year = years_ago(today, 1)
    three_year = years_ago(today, 3)
    return {
        "yield": latest_y,
        "date": latest_d,
        "pct_1y": percentile_rank(latest_y, [y for d, y in series if d >= one_year]),
        "pct_3y": percentile_rank(latest_y, [y for d, y in series if d >= three_year]),
    }


def _signal_rule_etf(p: float | None, premium: float | None) -> tuple[str, str]:
    """ETF 用绝对溢价做建议，1 年分位只作背景。

    溢价是均值回归的"成本"，绝对值比 1 年分位更可执行：
    <3% 加仓、3-8% 可买、8-12% 持有、>12% 暂停。
    """
    if premium is None:
        return ("数据不足", "无溢价")
    if premium < 3:
        return ("可加仓", f"溢价{premium:+.1f}%")
    if premium < 8:
        return ("可买", f"溢价{premium:+.1f}%")
    if premium < 12:
        return ("持有", f"溢价{premium:+.1f}%")
    return ("暂停/减仓", f"溢价{premium:+.1f}%")


def _signal_rule_bond(cn10: dict | None) -> tuple[str, str]:
    """10Y 收益率分位 → 债券基金建议（收益率高=便宜=可加仓）。"""
    if not cn10 or cn10.get("pct_1y") is None:
        return ("按计划定投", "10Y 数据不足")
    p = cn10["pct_1y"]
    y = cn10["yield"]
    if p < 25:
        return ("基础定投，不加速", f"10Y{y:.2f}%")
    if p < 50:
        return ("持有", f"10Y{y:.2f}%")
    if p < 75:
        return ("可买", f"10Y{y:.2f}%")
    return ("可加仓", f"10Y{y:.2f}%")


# ---------------------------------------------------------------------------
# rates（顶层命令：中国国债收益率 + 分位）
# ---------------------------------------------------------------------------

_RATES_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_RATES_PARAMS = {
    "reportName": "RPTA_WEB_TREASURYYIELD",
    "columns": "ALL",
    "sortColumns": "SOLAR_DATE",
    "sortTypes": "-1",
    "pageSize": "1000",
    "pageNumber": "1",
}
_RATES_FIELDS = {
    "y2": "EMM00588704",
    "y5": "EMM00166462",
    "y10": "EMM00166466",
    "y30": "EMM00166469",
}


@app.command()
def rates():
    """更新并显示中国国债收益率（2Y/5Y/10Y/30Y）+ 1年/3年/5年分位

    示例:
        fcli rates
    """
    run_command(_rates(), "获取国债收益率失败")


async def _rates():
    """拉取国债收益率历史 → 落库 → 计算分位 → 展示。"""
    from fcli.premium import percentile_rank

    with ConsolePresenter.status("获取中国国债收益率..."):
        rows: list[dict] = []
        for page in range(1, 10):
            params = dict(_RATES_PARAMS, pageNumber=str(page))
            data = await http_client.fetch(_RATES_URL, params=params)
            batch = (data or {}).get("result", {}).get("data", [])
            if not batch:
                break
            rows.extend(batch)
        series: list[dict] = []
        for row in rows:
            d = row.get("SOLAR_DATE")
            if not d:
                continue
            item = {"date": date.fromisoformat(str(d)[:10])}
            for key, field in _RATES_FIELDS.items():
                v = row.get(field)
                item[key] = float(v) if v is not None else None
            series.append(item)
        if not series:
            ConsolePresenter.print_warning("未获取到国债收益率数据")
            return
        series.sort(key=lambda x: x["date"])
        async with db.session():
            await db.execute_many(
                """
                INSERT OR REPLACE INTO treasury_yield_history (trade_date, y2, y5, y10, y30)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(x["date"].isoformat(), x["y2"], x["y5"], x["y10"], x["y30"]) for x in series],
            )
        latest = series[-1]
        today = date.today()
        windows = {
            "1年": date(today.year - 1, today.month, today.day),
            "3年": date(today.year - 3, today.month, today.day),
            "5年": date(today.year - 5, today.month, today.day),
        }
        stats: list[dict] = []
        for label, key in (("2Y", "y2"), ("5Y", "y5"), ("10Y", "y10"), ("30Y", "y30")):
            if latest.get(key) is None:
                continue
            item = {"tenor": label, "latest": latest[key]}
            for name, start in windows.items():
                item[name] = percentile_rank(
                    latest[key], [x[key] for x in series if x["date"] >= start and x.get(key) is not None]
                )
            stats.append(item)
    ConsolePresenter.print_rates_table(stats)
    ConsolePresenter.print_info("收益率分位高=债券便宜=可加仓；低=债券贵=新增放缓。")
    ConsolePresenter.print_info(
        f"数据：东财 RPTA_WEB_TREASURYYIELD，{series[0]['date']} 至 {latest['date']}，共 {len(series)} 条，已存 treasury_yield_history。"
    )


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
    render.print_premium_table(records, saved=saved)
    stats = run_command(_premium_stats(selected), "统计溢价百分位失败")
    if stats:
        render.print_premium_stats(stats)


async def _update_premium_history(codes: list[str] | None, since: date | None):
    async with db.session():
        return await premium_service.update_history(codes, start_date=since)


async def _premium_stats(codes: list[str]):
    async with db.session():
        return await premium_service.get_percentile_stats(codes)


# ---------------------------------------------------------------------------
# gold（顶层命令：黄金月度复核）
# ---------------------------------------------------------------------------


@app.command()
def gold(
    skip_imf: Annotated[bool, typer.Option("--skip-imf", help="跳过 IMF 央行持仓（快查金价与宏观）")] = False,
    save: Annotated[Path | None, typer.Option("--save", help="将拉取到的原始数据落盘到指定目录")] = None,
) -> None:
    """黄金月度复核：伦敦金日线/200日均线 + FRED/ECB 宏观 + IMF 央行净购金

    示例:
        fcli gold
        fcli gold --skip-imf
        fcli gold --save /tmp/gold-snapshot
    """
    snapshot = run_command(_fetch_gold(include_imf=not skip_imf, save_dir=save), "获取黄金数据失败")
    render.print_gold_report(snapshot)


async def _fetch_gold(*, include_imf: bool, save_dir: Path | None) -> GoldSnapshot:
    with ConsolePresenter.status("获取黄金行情、宏观与央行数据..."):
        return await gold_service.fetch_snapshot(include_imf=include_imf, save_dir=save_dir)


if __name__ == "__main__":
    app()
