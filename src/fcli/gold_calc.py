"""黄金月度复核纯模型、解析器与指标计算（无网络/文件 I/O）。"""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

OZ_TO_TONNES = 0.0311034768 / 1000.0
OZ_TO_GRAMS = 31.1034768

_SINA_JSONP_RE = re.compile(r"var\s+_x=\((\[.*\])\);", re.S)
_PERIOD_RE = re.compile(r"^(\d{4})-?M?(\d{2})$")
_IMF_AGG_RE = re.compile(r"^G[0-9X]")
_IMF_ORG_CODES = frozenset({"BIS", "IMF", "ECU", "ECB"})


class GoldPriceBar(BaseModel):
    trade_date: date
    open: float
    high: float
    low: float
    close: float


class GoldPriceSummary(BaseModel):
    symbol: str = "XAU"
    latest_date: date
    close: float
    prev_close: float | None = None
    day_change_pct: float | None = None
    ytd_pct: float | None = None
    high_52w: float
    high_52w_date: date
    drawdown_from_52w_pct: float
    ma50: float | None = None
    ma200: float | None = None
    vs_ma200_pct: float | None = None
    above_ma200: bool | None = None
    cny_per_gram: float | None = None


class MacroMetric(BaseModel):
    series_id: str
    label: str
    unit: str
    latest_date: date
    latest_value: float
    ytd_change: float | None = None
    ytd_change_pct: float | None = None
    ytd_high: float | None = None


class QuarterNetChange(BaseModel):
    label: str
    start_period: str
    end_period: str
    net_tonnes: float


class CountryChange(BaseModel):
    country: str
    latest_tonnes: float
    change_12m_tonnes: float


class ChinaMonthlyPoint(BaseModel):
    period: str
    tonnes: float
    mom_tonnes: float | None = None


class CentralBankSummary(BaseModel):
    base_period: str
    prev_12m_period: str
    prev_24m_period: str
    same_country_count: int
    total_base_tonnes: float
    net_12m_tonnes: float
    prev_net_12m_tonnes: float
    quarter_country_count: int
    quarters: list[QuarterNetChange] = Field(default_factory=list)
    two_quarter_net_sell: bool = False
    top_buyers: list[CountryChange] = Field(default_factory=list)
    top_sellers: list[CountryChange] = Field(default_factory=list)
    china_recent: list[ChinaMonthlyPoint] = Field(default_factory=list)


class GoldSnapshot(BaseModel):
    fetched_date: date
    price: GoldPriceSummary | None = None
    macro: list[MacroMetric] = Field(default_factory=list)
    central_banks: CentralBankSummary | None = None
    errors: list[str] = Field(default_factory=list)
    saved_files: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 纯函数解析与计算层
# ---------------------------------------------------------------------------


def parse_sina_kline(raw: str) -> list[GoldPriceBar]:
    """解析新浪外盘期货日线 JSONP 响应，返回按日期升序排列的 K 线列表。"""
    match = _SINA_JSONP_RE.search(raw)
    if not match:
        raise ValueError("新浪 K 线 JSONP 格式无法识别")
    items = json.loads(match.group(1))
    bars: list[GoldPriceBar] = []
    for item in items:
        try:
            bars.append(
                GoldPriceBar(
                    trade_date=date.fromisoformat(str(item["date"])),
                    open=float(item["open"]),
                    high=float(item["high"]),
                    low=float(item["low"]),
                    close=float(item["close"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    bars.sort(key=lambda b: b.trade_date)
    if not bars:
        raise ValueError("新浪 K 线返回空序列")
    return bars


def compute_price_summary(
    bars: list[GoldPriceBar],
    *,
    symbol: str = "XAU",
    usdcny: float | None = None,
) -> GoldPriceSummary:
    """计算伦敦金现价、YTD、52 周回撤、50/200 日均线与人民币克价。"""
    if not bars:
        raise ValueError("K 线为空，无法汇总金价")
    ordered = sorted(bars, key=lambda b: b.trade_date)
    latest = ordered[-1]
    prev_close = ordered[-2].close if len(ordered) >= 2 else None
    day_change_pct = ((latest.close / prev_close - 1) * 100) if prev_close and prev_close > 0 else None

    # YTD：相对上一年最后一个交易日收盘
    prev_year_bars = [b for b in ordered if b.trade_date.year < latest.trade_date.year]
    ytd_base = prev_year_bars[-1].close if prev_year_bars else None
    ytd_pct = ((latest.close / ytd_base - 1) * 100) if ytd_base and ytd_base > 0 else None

    # 近 52 周（366 自然日内）盘中最高价及回撤
    cutoff_52w = date.fromordinal(latest.trade_date.toordinal() - 366)
    recent_52w = [b for b in ordered if b.trade_date >= cutoff_52w] or ordered
    peak_bar = max(recent_52w, key=lambda b: b.high)
    drawdown_52w = (latest.close / peak_bar.high - 1) * 100 if peak_bar.high > 0 else 0.0

    closes = [b.close for b in ordered]
    ma50 = sum(closes[-50:]) / 50 if len(closes) >= 50 else None
    ma200 = sum(closes[-200:]) / 200 if len(closes) >= 200 else None
    vs_ma200_pct = ((latest.close / ma200 - 1) * 100) if ma200 and ma200 > 0 else None
    above_ma200 = (latest.close >= ma200) if ma200 is not None else None
    cny_per_gram = (latest.close * usdcny / OZ_TO_GRAMS) if usdcny and usdcny > 0 else None

    return GoldPriceSummary(
        symbol=symbol,
        latest_date=latest.trade_date,
        close=latest.close,
        prev_close=prev_close,
        day_change_pct=day_change_pct,
        ytd_pct=ytd_pct,
        high_52w=peak_bar.high,
        high_52w_date=peak_bar.trade_date,
        drawdown_from_52w_pct=drawdown_52w,
        ma50=ma50,
        ma200=ma200,
        vs_ma200_pct=vs_ma200_pct,
        above_ma200=above_ma200,
        cny_per_gram=cny_per_gram,
    )


def parse_fred_observations(payload: dict[str, Any]) -> list[tuple[date, float]]:
    """解析 FRED observations JSON，过滤缺失点 '.' 并按日期升序返回。"""
    out: list[tuple[date, float]] = []
    for obs in payload.get("observations", []):
        raw_val = obs.get("value")
        raw_date = obs.get("date")
        if raw_val in (None, ".") or not raw_date:
            continue
        try:
            out.append((date.fromisoformat(str(raw_date)), float(raw_val)))
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda item: item[0])
    return out


def parse_ecb_usdcny(payload: dict[str, Any]) -> list[tuple[date, float]]:
    """解析 ECB frankfurter USDCNY 历史序列。"""
    rates = payload.get("rates", {})
    out: list[tuple[date, float]] = []
    for d_str, entry in rates.items():
        if not isinstance(entry, dict) or "CNY" not in entry:
            continue
        try:
            out.append((date.fromisoformat(str(d_str)), float(entry["CNY"])))
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda item: item[0])
    return out


def compute_macro_metric(
    series_id: str,
    label: str,
    unit: str,
    obs: list[tuple[date, float]],
) -> MacroMetric:
    """计算单个宏观序列的最新值、年初至今变动与年内最高。"""
    if not obs:
        raise ValueError(f"宏观序列 {series_id} 无有效观测值")
    ordered = sorted(obs, key=lambda item: item[0])
    latest_date, latest_val = ordered[-1]
    this_year = [v for d, v in ordered if d.year == latest_date.year]
    prev_year = [v for d, v in ordered if d.year < latest_date.year]
    ytd_base = prev_year[-1] if prev_year else (this_year[0] if this_year else None)
    ytd_change = (latest_val - ytd_base) if ytd_base is not None else None
    ytd_change_pct = ((latest_val / ytd_base - 1) * 100) if ytd_base and ytd_base > 0 else None
    ytd_high = max(this_year) if this_year else None
    return MacroMetric(
        series_id=series_id,
        label=label,
        unit=unit,
        latest_date=latest_date,
        latest_value=latest_val,
        ytd_change=ytd_change,
        ytd_change_pct=ytd_change_pct,
        ytd_high=ytd_high,
    )


def _extract_sdmx_code(val: Any, depth: int = 0) -> str:
    if not isinstance(val, dict):
        return str(val) if isinstance(val, str) else ""
    for key in ("id", "value"):
        v = val.get(key)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, dict) and depth < 3:
            nested = _extract_sdmx_code(v, depth + 1)
            if nested:
                return nested
    return ""


def _normalize_period(raw: str) -> str | None:
    m = _PERIOD_RE.match(raw.strip())
    if not m:
        return None
    return f"{m.group(1)}-{m.group(2)}"


def _shift_period(period: str, months: int) -> str:
    y, m = int(period[:4]), int(period[5:7])
    total = y * 12 + (m - 1) + months
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def parse_imf_sdmx(payload: dict[str, Any]) -> dict[str, dict[str, float]]:
    """解析 IMF SDMX 3.0 黄金储备 JSON，返回 {country_code: {YYYY-MM: tonnes}}。

    自动过滤聚合分组代码（以 'G' 开头，如 G001/G163）并从金衡盎司换算为吨。
    """
    data = payload.get("data", {})
    datasets = data.get("dataSets", [])
    structures = data.get("structures", [])
    by_country: dict[str, dict[str, float]] = {}

    for ds in datasets:
        st_idx = ds.get("structure", 0)
        if not isinstance(st_idx, int) or st_idx >= len(structures):
            continue
        st = structures[st_idx]
        sdims = st.get("dimensions", {}).get("series", [])
        odims = st.get("dimensions", {}).get("observation", [])
        if not sdims or not odims:
            continue

        area_dim_pos = next((i for i, d in enumerate(sdims) if d.get("id") == "REF_AREA"), 0)
        area_values = sdims[area_dim_pos].get("values", [])
        periods = [_normalize_period(_extract_sdmx_code(v)) for v in odims[0].get("values", [])]

        for key, sdata in ds.get("series", {}).items():
            idx = [int(x) for x in key.split(":")]
            if area_dim_pos >= len(idx) or idx[area_dim_pos] >= len(area_values):
                continue
            area = _extract_sdmx_code(area_values[idx[area_dim_pos]])
            if not area or _IMF_AGG_RE.match(area) or area in _IMF_ORG_CODES:
                continue
            target = by_country.setdefault(area, {})
            for obs_k, obs_v in sdata.get("observations", {}).items():
                pos = int(obs_k)
                if pos >= len(periods):
                    continue
                period = periods[pos]
                if period is None:
                    continue
                raw_num = obs_v[0] if isinstance(obs_v, list) else obs_v
                try:
                    target[period] = float(raw_num) * OZ_TO_TONNES
                except (TypeError, ValueError):
                    continue

    return {c: obs for c, obs in by_country.items() if obs}


def compute_cb_summary(by_country: dict[str, dict[str, float]]) -> CentralBankSummary:
    """基于同一批报告国家，计算 12 个月净购金对比、近 4 季度趋势与中国逐月。"""
    if not by_country:
        raise ValueError("IMF 央行持仓为空")

    # 统计每个月份有数据的国家数，选出覆盖充足（≥ max_count 的 60%）的最新月份作为基准月
    period_counts: dict[str, int] = {}
    for series in by_country.values():
        for p in series:
            period_counts[p] = period_counts.get(p, 0) + 1

    max_count = max(period_counts.values())
    threshold = max(1, int(max_count * 0.6))
    candidate_periods = sorted(
        p
        for p, cnt in period_counts.items()
        if cnt >= threshold and _shift_period(p, -12) in period_counts and _shift_period(p, -24) in period_counts
    )
    if not candidate_periods:
        # 回退：取有前 12/24 月数据的最新月份
        candidate_periods = sorted(
            p
            for p in period_counts
            if _shift_period(p, -12) in period_counts and _shift_period(p, -24) in period_counts
        )
    if not candidate_periods:
        raise ValueError("IMF 数据跨度不足 24 个月，无法计算同比净购金")

    base_p = candidate_periods[-1]
    p12 = _shift_period(base_p, -12)
    p24 = _shift_period(base_p, -24)

    same = sorted(c for c, s in by_country.items() if p24 in s and p12 in s and base_p in s)
    if not same:
        raise ValueError(f"三期（{p24}/{p12}/{base_p}）无共同覆盖国家")

    tot24 = sum(by_country[c][p24] for c in same)
    tot12 = sum(by_country[c][p12] for c in same)
    tot0 = sum(by_country[c][base_p] for c in same)

    changes = [
        CountryChange(
            country=c,
            latest_tonnes=by_country[c][base_p],
            change_12m_tonnes=by_country[c][base_p] - by_country[c][p12],
        )
        for c in same
    ]
    top_buyers = sorted(
        (x for x in changes if x.change_12m_tonnes > 0.5), key=lambda x: x.change_12m_tonnes, reverse=True
    )[:5]
    top_sellers = sorted((x for x in changes if x.change_12m_tonnes < -0.5), key=lambda x: x.change_12m_tonnes)[:5]

    # 近 4 个季度末（03/06/09/12）同批国家净增减，判断“连续两个季度净卖出”信号
    quarter_ends = sorted(
        p for p, cnt in period_counts.items() if p[5:7] in ("03", "06", "09", "12") and cnt >= threshold
    )
    quarters: list[QuarterNetChange] = []
    q_country_count = 0
    if len(quarter_ends) >= 2:
        pts = quarter_ends[-5:]  # 最多 5 个季末点 → 4 个季度
        q_same = [c for c, s in by_country.items() if all(p in s for p in pts)]
        q_country_count = len(q_same)
        if q_same:
            for a, b in zip(pts, pts[1:], strict=False):
                net = sum(by_country[c][b] - by_country[c][a] for c in q_same)
                q_num = int(b[5:7]) // 3
                quarters.append(
                    QuarterNetChange(
                        label=f"{b[:4]}Q{q_num}",
                        start_period=a,
                        end_period=b,
                        net_tonnes=net,
                    )
                )

    two_q_sell = len(quarters) >= 2 and quarters[-1].net_tonnes < 0 and quarters[-2].net_tonnes < 0

    # 中国逐月近 6 期
    china_recent: list[ChinaMonthlyPoint] = []
    chn = by_country.get("CHN", {})
    if chn:
        chn_periods = sorted(chn)[-6:]
        for p in chn_periods:
            prev_p = _shift_period(p, -1)
            mom = (chn[p] - chn[prev_p]) if prev_p in chn else None
            china_recent.append(ChinaMonthlyPoint(period=p, tonnes=chn[p], mom_tonnes=mom))

    return CentralBankSummary(
        base_period=base_p,
        prev_12m_period=p12,
        prev_24m_period=p24,
        same_country_count=len(same),
        total_base_tonnes=tot0,
        net_12m_tonnes=tot0 - tot12,
        prev_net_12m_tonnes=tot12 - tot24,
        quarter_country_count=q_country_count,
        quarters=quarters,
        two_quarter_net_sell=two_q_sell,
        top_buyers=top_buyers,
        top_sellers=top_sellers,
        china_recent=china_recent,
    )


# ---------------------------------------------------------------------------
# 服务层（网络抓取 + 组装，零新增依赖）
# ---------------------------------------------------------------------------


__all__ = [
    "OZ_TO_TONNES",
    "OZ_TO_GRAMS",
    "GoldPriceBar",
    "GoldPriceSummary",
    "MacroMetric",
    "QuarterNetChange",
    "CountryChange",
    "ChinaMonthlyPoint",
    "CentralBankSummary",
    "GoldSnapshot",
    "parse_sina_kline",
    "compute_price_summary",
    "parse_fred_observations",
    "parse_ecb_usdcny",
    "compute_macro_metric",
    "parse_imf_sdmx",
    "compute_cb_summary",
]
