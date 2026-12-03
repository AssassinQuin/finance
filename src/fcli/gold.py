"""黄金月度复核数据域：伦敦金日线 / 宏观逆风(FRED+ECB) / 全球央行持仓(IMF SDMX 3.0)。

零新增外部依赖（仅使用 aiohttp + pydantic + 标准库），直接服务《躺平.md》每月 28 日黄金复核：
1. 伦敦金现货日线（新浪 XAU）：现价、YTD、52 周回撤、50/200 日均线偏离、人民币折算价
2. 宏观指标（FRED + ECB frankfurter）：10Y TIPS、10Y 美债、联邦基金利率、美元宽基、USDCNY
3. 央行黄金持仓（IMF SDMX 3.0）：同批国家近 12 个月与近 4 季度净购金、主要买卖家、中国逐月

纯模型/解析/计算逻辑位于 ``fcli.gold_calc``，本模块只负责网络编排并 re-export 全部公共符号。
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import aiohttp

from fcli.config import config
from fcli.gold_calc import (
    OZ_TO_GRAMS,
    OZ_TO_TONNES,
    CentralBankSummary,
    ChinaMonthlyPoint,
    CountryChange,
    GoldPriceBar,
    GoldPriceSummary,
    GoldSnapshot,
    MacroMetric,
    QuarterNetChange,
    compute_cb_summary,
    compute_macro_metric,
    compute_price_summary,
    parse_ecb_usdcny,
    parse_fred_observations,
    parse_imf_sdmx,
    parse_sina_kline,
)
from fcli.http import HttpClient, http_client
from fcli.logger import LogContext, get_logger

logger = get_logger("fcli.gold")

SINA_KLINE_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_x=/GlobalFuturesService.getGlobalFuturesDailyKLine"
)
FRED_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"
ECB_FX_URL = "https://api.frankfurter.dev/v1/{start}.."
IMF_WILDCARD_URL = "https://api.imf.org/external/sdmx/3.0/data/dataflow/IMF.STA/IL/+/*.RGV_REVS.FTO.M"

FRED_SERIES: tuple[tuple[str, str, str], ...] = (
    ("DFII10", "10Y TIPS 实际利率", "%"),
    ("DGS10", "10Y 美债收益率", "%"),
    ("DFF", "联邦基金有效利率", "%"),
    ("DTWEXBGS", "美元广义指数", ""),
)


class GoldService:
    """拉取黄金月度复核所需全部通道并汇总。"""

    def __init__(self, client: HttpClient | None = None) -> None:
        self._http = client or http_client

    def _proxy_url(self) -> str | None:
        return config.proxy_https or config.proxy_http or None

    async def _fetch_text(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 45.0,
        prefer_proxy: bool = False,
    ) -> str:
        """复用全局 HttpClient session，直连 / 代理自动切换重试；全部失败抛出 RuntimeError（R12 显性失败）。"""
        proxy = self._proxy_url()
        routes: list[str | None]
        if proxy:
            routes = [proxy, None, proxy] if prefer_proxy else [None, proxy, None]
        else:
            routes = [None, None]

        req_headers = {
            "User-Agent": config.http_user_agent,
            "Accept-Encoding": "gzip, deflate",
        }
        if headers:
            req_headers.update(headers)

        session = await self._http.get_session()
        client_timeout = aiohttp.ClientTimeout(total=timeout)
        last_err = "unknown error"
        for idx, route_proxy in enumerate(routes):
            try:
                async with session.get(
                    url,
                    params=params,
                    headers=req_headers,
                    proxy=route_proxy,
                    timeout=client_timeout,
                ) as resp:
                    text = await resp.text()
                    if resp.status == 200:
                        return text
                    last_err = f"HTTP {resp.status}"
                    if resp.status in (400, 401, 403, 404):
                        break
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
            if idx + 1 < len(routes):
                await asyncio.sleep(0.8 * (idx + 1))

        raise RuntimeError(last_err)

    async def fetch_sina_xau(self, symbol: str = "XAU") -> tuple[list[GoldPriceBar], str]:
        raw = await self._fetch_text(
            SINA_KLINE_URL,
            params={"symbol": symbol},
            headers={"Referer": "https://finance.sina.com.cn/"},
            timeout=30.0,
            prefer_proxy=False,
        )
        return parse_sina_kline(raw), raw

    async def fetch_ecb_usdcny(self, since_year: int) -> tuple[list[tuple[date, float]], str]:
        url = ECB_FX_URL.format(start=f"{since_year}-01-01")
        raw = await self._fetch_text(
            url,
            params={"base": "USD", "symbols": "CNY"},
            timeout=30.0,
            prefer_proxy=False,
        )
        return parse_ecb_usdcny(json.loads(raw)), raw

    async def fetch_fred_series(
        self,
        series_id: str,
        *,
        since: str,
        api_key: str,
    ) -> tuple[list[tuple[date, float]], str]:
        raw = await self._fetch_text(
            FRED_OBS_URL,
            params={
                "series_id": series_id,
                "file_type": "json",
                "api_key": api_key,
                "sort_order": "asc",
                "observation_start": since,
            },
            timeout=30.0,
            prefer_proxy=False,
        )
        return parse_fred_observations(json.loads(raw)), raw

    async def fetch_imf_reserves(self, since_ym: str) -> tuple[dict[str, dict[str, float]], str]:
        raw = await self._fetch_text(
            IMF_WILDCARD_URL,
            params={"c[TIME_PERIOD]": f"ge:{since_ym}", "format": "jsondata"},
            headers={"Accept": "application/json"},
            timeout=90.0,
            prefer_proxy=True,
        )
        return parse_imf_sdmx(json.loads(raw)), raw

    async def fetch_snapshot(
        self,
        *,
        include_imf: bool = True,
        save_dir: Path | None = None,
    ) -> GoldSnapshot:
        """并发拉取金价、宏观与央行数据，单通道失败写入 errors 而不吞错。"""
        today = date.today()
        since_macro_year = today.year - 2
        since_macro = f"{since_macro_year}-01-01"
        since_imf = f"{today.year - 3}-{today.month:02d}"

        errors: list[str] = []
        saved: list[str] = []
        if save_dir is not None:
            save_dir.mkdir(parents=True, exist_ok=True)

        def _save(filename: str, content: str) -> None:
            if save_dir is None:
                return
            out_path = save_dir / filename
            out_path.write_text(content, encoding="utf-8")
            saved.append(str(out_path))

        sina_task = asyncio.create_task(self.fetch_sina_xau("XAU"))
        ecb_task = asyncio.create_task(self.fetch_ecb_usdcny(since_macro_year))

        fred_key = config.fred_api_key.strip()
        fred_tasks: dict[str, tuple[str, str, asyncio.Task[tuple[list[tuple[date, float]], str]]]] = {}
        if fred_key:
            for sid, label, unit in FRED_SERIES:
                fred_tasks[sid] = (
                    label,
                    unit,
                    asyncio.create_task(self.fetch_fred_series(sid, since=since_macro, api_key=fred_key)),
                )
        else:
            errors.append("FRED: 未配置 FRED_API_KEY（可在 .env 中设置 FRED_API_KEY 或 FCLI_FRED_API_KEY）")

        imf_task = asyncio.create_task(self.fetch_imf_reserves(since_imf)) if include_imf else None

        # 1. ECB USDCNY
        usdcny_latest: float | None = None
        macro_metrics: list[MacroMetric] = []
        try:
            fx_obs, fx_raw = await ecb_task
            _save("ecb-usdcny.json", fx_raw)
            if fx_obs:
                usdcny_latest = fx_obs[-1][1]
                macro_metrics.append(compute_macro_metric("USDCNY", "美元/人民币 (ECB)", "", fx_obs))
        except Exception as exc:  # noqa: BLE001
            logger.warning("gold channel failed", context=LogContext(operation="gold", source="ecb", error=str(exc)))
            errors.append(f"ECB USDCNY: {exc}")

        # 2. 新浪伦敦金日线
        price_summary: GoldPriceSummary | None = None
        try:
            bars, sina_raw = await sina_task
            _save("sina-XAU.txt", sina_raw)
            price_summary = compute_price_summary(bars, symbol="XAU", usdcny=usdcny_latest)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "gold channel failed", context=LogContext(operation="gold", source="sina_xau", error=str(exc))
            )
            errors.append(f"新浪 XAU: {exc}")

        # 3. FRED 宏观序列
        for sid, (label, unit, task) in fred_tasks.items():
            try:
                obs, raw = await task
                _save(f"fred-{sid}.json", raw)
                macro_metrics.append(compute_macro_metric(sid, label, unit, obs))
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "gold channel failed",
                    context=LogContext(operation="gold", source=f"fred:{sid}", error=str(exc)),
                )
                errors.append(f"FRED {sid}: {exc}")

        # 4. IMF 央行储备
        cb_summary: CentralBankSummary | None = None
        if imf_task is not None:
            try:
                by_country, imf_raw = await imf_task
                _save("imf-gold-wildcard.json", imf_raw)
                cb_summary = compute_cb_summary(by_country)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "gold channel failed", context=LogContext(operation="gold", source="imf", error=str(exc))
                )
                errors.append(f"IMF 央行储备: {exc}")

        if price_summary is None and not macro_metrics and cb_summary is None:
            raise RuntimeError("所有黄金数据通道均失败: " + "; ".join(errors))

        return GoldSnapshot(
            fetched_date=today,
            price=price_summary,
            macro=macro_metrics,
            central_banks=cb_summary,
            errors=errors,
            saved_files=saved,
        )


gold_service = GoldService()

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
    "GoldService",
    "gold_service",
    "parse_sina_kline",
    "compute_price_summary",
    "parse_fred_observations",
    "parse_ecb_usdcny",
    "compute_macro_metric",
    "parse_imf_sdmx",
    "compute_cb_summary",
]
