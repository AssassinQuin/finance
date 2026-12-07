"""FCLI 命令入口：默认行情 / watchlist / premium / gold."""

import asyncio
from datetime import date
from pathlib import Path
from typing import Annotated

import typer

from fcli import db, render
from fcli.cache import file_cache
from fcli.codemap import code_mapper
from fcli.exceptions import AssetNotFoundError
from fcli.gold import GoldSnapshot, gold_service
from fcli.http import http_client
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
    help="FCLI - 自选行情/折溢价/信号 小工具",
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
    """默认 fin：更新数据 + 简洁信号表（代码/名称/现价/涨跌/信号/建议）。"""
    with ConsolePresenter.status("更新自选数据..."):
        assets = await watchlist_service.list_assets()
        if not assets:
            ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
            return
        quotes = await quote_service.fetch_all(assets)
        async with db.session():
            await _record_history_snapshot(quotes)
            await _auto_refresh(assets)
            n_rates = await _auto_rates()
            n_val = await _auto_valuations()
            premium, pct = await asyncio.gather(_latest_premiums(assets), _percentile_rows(assets))
            trends = {a.code: await _trend(a) for a in assets}
        cn10 = await _cn10y_percentile()
        valuations = await _fetch_equity_valuations()
        rows = _build_signal_rows(assets, quotes, premium, pct, trends, valuations, cn10)
    ConsolePresenter.print_compact_signal_table(rows)
    ConsolePresenter.print_info(
        f"数据已更新：国债 {n_rates} 条、估值 {n_val} 条、ETF 溢价/净值历史"
    )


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


async def _auto_rates() -> int:
    """自动更新国债收益率历史（2Y/5Y/10Y/30Y），fin 运行时静默执行。"""
    try:
        rows: list[dict] = []
        for page in range(1, 10):
            params = dict(_RATES_PARAMS, pageNumber=str(page))
            data = await http_client.fetch(_RATES_URL, params=params)
            batch = (data or {}).get("result", {}).get("data", [])
            if not batch:
                break
            rows.extend(batch)
        if not rows:
            return 0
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
        return await db.execute_many(
            """
            INSERT OR REPLACE INTO treasury_yield_history (trade_date, y2, y5, y10, y30)
            VALUES (?, ?, ?, ?, ?)
            """,
            values,
        )
    except Exception as e:
        logger.warning(f"auto rates failed: {e}")
        return 0


async def _auto_valuations() -> int:
    """自动更新指数估值（PE/PB/分位/股息率），fin 运行时静默执行。"""
    try:
        data = await http_client.fetch(
            "https://danjuanfunds.com/djapi/index_eva/dj",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://danjuanfunds.com/"},
        )
        items = (data or {}).get("data", {}).get("items", [])
        if not items:
            return 0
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
    except Exception as e:
        logger.warning(f"auto valuations failed: {e}")
        return 0


async def _auto_refresh(assets: list[Asset]) -> None:
    """fin 一条命令的全量自愈：watchlist ETF 溢价 5 年更新 + 全资产 5 年价格回填。

    全部 upsert 幂等（重复跑只补新日期）；单步失败 warning 不阻塞行情（R12）。
    """
    from datetime import date as _date

    from fcli.times import years_ago

    five_years_ago = years_ago(_date.today(), 5)
    etf_codes = [a.code for a in assets if a.type == AssetType.FUND and _is_etf_asset(a)]
    try:
        if etf_codes:
            await premium_service.update_history(etf_codes, start_date=five_years_ago)
    except Exception as e:
        logger.warning(f"auto premium refresh failed: {e}")
    try:
        await history_service.backfill(assets, since=five_years_ago)
    except Exception as e:
        logger.warning(f"auto history backfill failed: {e}")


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
    "110020": "SH000300",   # 沪深300
}


async def _fetch_equity_valuations() -> dict[str, dict]:
    """蛋卷指数估值：PE/PB/分位（0-1 转百分比）。"""
    try:
        data = await http_client.fetch(
            "https://danjuanfunds.com/djapi/index_eva/dj",
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://danjuanfunds.com/"},
        )
        items = (data or {}).get("data", {}).get("items", [])
        out: dict[str, dict] = {}
        for it in items:
            out[it.get("index_code", "")] = {
                "name": it.get("name", ""),
                "pe": it.get("pe", 0) or 0,
                "pb": it.get("pb", 0) or 0,
                "pe_pct": (it.get("pe_percentile") or 0) * 100,
                "pb_pct": (it.get("pb_percentile") or 0) * 100,
                "yield": (it.get("yeild") or 0) * 100,
                "date": it.get("date", ""),
            }
        return out
    except Exception as e:
        logger.warning(f"equity valuation fetch failed: {e}")
        return {}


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


async def _signal():
    """自选信号表：ETF 看溢价；债券看 10Y；股票看 PE+趋势；黄金看趋势。"""
    with ConsolePresenter.status("生成自选信号..."):
        assets = await watchlist_service.list_assets()
        if not assets:
            ConsolePresenter.print_warning("自选股列表为空，使用 'fcli watchlist add <代码>' 添加")
            return
        quotes = await quote_service.fetch_all(assets)
        async with db.session():
            premium, pct = await asyncio.gather(_latest_premiums(assets), _percentile_rows(assets))
            trends = {a.code: await _trend(a) for a in assets}
        cn10 = await _cn10y_percentile()
        valuations = await _fetch_equity_valuations()
        rows = _build_signal_rows(assets, quotes, premium, pct, trends, valuations, cn10)
    ConsolePresenter.print_signal_table(rows)
    ConsolePresenter.print_info("分位%：ETF=溢价1年分位；股票=PE分位；债券=10Y 1年分位；黄金=—。")
    ConsolePresenter.print_info("不加量=基础定投继续、只是不加速；暂停新增=停止新钱。")
    ConsolePresenter.print_info("ETF 看绝对溢价：<3% 加仓、3-8% 可买、8-12% 持有、>12% 暂停。")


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
    """中国 10Y 国债收益率 + 1年/3年分位（债券基金信号口径）。"""
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    params = {
        "reportName": "RPTA_WEB_TREASURYYIELD",
        "columns": "ALL",
        "sortColumns": "SOLAR_DATE",
        "sortTypes": "-1",
        "pageSize": "1000",
        "pageNumber": "1",
    }
    try:
        from fcli.premium import percentile_rank

        data = await http_client.fetch(url, params=params)
        rows = (data or {}).get("result", {}).get("data", [])
        series: list[tuple[date, float]] = []
        for row in rows:
            d = row.get("SOLAR_DATE")
            y = row.get("EMM00166466")
            if d and y is not None:
                series.append((date.fromisoformat(str(d)[:10]), float(y)))
        if not series:
            return None
        series.sort()
        latest_d, latest_y = series[-1]
        today = date.today()
        one_year = date(today.year - 1, today.month, today.day)
        three_year = date(today.year - 3, today.month, today.day)
        return {
            "yield": latest_y,
            "date": latest_d,
            "pct_1y": percentile_rank(latest_y, [y for d, y in series if d >= one_year]),
            "pct_3y": percentile_rank(latest_y, [y for d, y in series if d >= three_year]),
        }
    except Exception as e:
        logger.warning(f"cn10y fetch failed: {e}")
        return None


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
    if not cn10:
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
                [
                    (x["date"].isoformat(), x["y2"], x["y5"], x["y10"], x["y30"])
                    for x in series
                ],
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
                item[name] = percentile_rank(latest[key], [x[key] for x in series if x["date"] >= start and x.get(key) is not None])
            stats.append(item)
    ConsolePresenter.print_rates_table(stats)
    ConsolePresenter.print_info("收益率分位高=债券便宜=可加仓；低=债券贵=新增放缓。")
    ConsolePresenter.print_info(f"数据：东财 RPTA_WEB_TREASURYYIELD，{series[0]['date']} 至 {latest['date']}，共 {len(series)} 条，已存 treasury_yield_history。")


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
