"""FCPI (Financial Crisis Pressure Index) data scraper.

混合数据源策略：
  - FRED API 自动抓取（美10Y/VIX/HY利差/期限溢价/美元指数）—— 需 FCLI__API__FRED
  - akshare 自动抓取（中国 10Y 国债）—— asyncio.to_thread 避免阻塞
  - 难抓指标（基差交易/CAPE/MOVE 等）由 service 层用默认值 + --override

无 api_key / 抓取失败时返回 None，service 层降级为默认值并标注 source_tag。
"""

import asyncio
import json

from ...core.config import Settings, config
from ...core.models.fcpi import INDICATOR_SPECS
from ...infra.http_client import HttpClient, http_client
from ...utils.logger import get_logger

logger = get_logger("fcli.scraper.fcpi")


class FCPIScraper:
    """抓取 FCPI 自动指标（FRED + akshare）。不算分，只返回原始值。"""

    def __init__(self, http_client_instance: HttpClient | None = None, settings: Settings | None = None):
        self._config = settings or config
        self._http_client = http_client_instance or http_client

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False

    async def fetch_fred_series(self, series_id: str) -> tuple[float | None, str | None]:
        """抓 FRED 单个 series 的最新值。返回 (value, date)。

        无 api_key 或失败时返回 (None, None)，不抛异常（service 层降级）。
        """
        api_key = self._config.api.fred
        if not api_key:
            logger.debug("FRED api_key 未配置，跳过 %s", series_id)
            return None, None

        url = (
            f"{self._config.datasource.fcpi.fred_series_url}"
            f"?series_id={series_id}&api_key={api_key}&file_type=json&limit=1&sort_order=desc"
        )
        try:
            raw = await self._http_client.get_binary(
                url,
                use_proxy=bool(self._config.proxy.enabled),
                timeout=30,
            )
            if not raw:
                return None, None
            data = json.loads(raw)
            observations = data.get("observations", [])
            if not observations:
                return None, None
            latest = observations[-1]
            val = latest.get("value")
            if val in (None, ".", ""):
                return None, None
            return float(val), latest.get("date")
        except Exception as e:
            logger.warning("FRED 抓取 %s 失败: %s", series_id, e)
            return None, None

    async def fetch_cn_10y(self) -> tuple[float | None, str | None]:
        """通过 akshare 抓中国 10Y 国债收益率（最新）。

        akshare bond_zh_us_rate() 返回中美国债收益率历史；列名实测为
        含「中国」+「10」的列。失败时降级返回 (None, None)。
        """
        try:
            return await asyncio.to_thread(self._fetch_cn_10y_sync)
        except Exception as e:
            logger.warning("akshare 抓中国10Y失败: %s", e)
            return None, None

    def _fetch_cn_10y_sync(self) -> tuple[float | None, str | None]:
        import akshare as ak

        df = ak.bond_zh_us_rate()
        if df is None or df.empty:
            return None, None

        # 找含「中国」「10」的列（兼容不同 akshare 版本的列名）
        cn_10y_col = None
        for col in df.columns:
            col_str = str(col)
            if "中国" in col_str and "10" in col_str:
                cn_10y_col = col
                break
        if cn_10y_col is None:
            logger.warning("akshare bond_zh_us_rate 未找到中国10Y列，实际列: %s", list(df.columns))
            return None, None

        series = df[cn_10y_col].dropna()
        if series.empty:
            return None, None

        # 日期列（通常是第一列 "日期"）
        date_col = df.columns[0]
        last_idx = series.index[-1]
        try:
            date_val = str(df.loc[last_idx, date_col])[:10]
        except Exception:
            date_val = None

        return float(series.iloc[-1]), date_val

    async def fetch_kechuang_pe(self) -> tuple[float | None, str | None]:
        """中证指数官网抓科创50 PE-TTM（akshare stock_zh_index_value_csindex symbol=000688）"""
        try:
            return await asyncio.to_thread(self._fetch_kechuang_pe_sync)
        except Exception as e:
            logger.warning("akshare 抓科创50 PE 失败: %s", e)
            return None, None

    def _fetch_kechuang_pe_sync(self) -> tuple[float | None, str | None]:
        import akshare as ak

        df = ak.stock_zh_index_value_csindex(symbol="000688")
        if df is None or df.empty:
            return None, None
        latest = df.iloc[-1]
        pe = latest.get("市盈率1")
        try:
            pe = float(pe)
        except (ValueError, TypeError):
            return None, None
        if pe != pe:  # NaN 自检（NaN != NaN），避免 import pandas
            return None, None
        date_val = str(latest.get("日期", ""))[:10]
        return pe, date_val

    async def fetch_auto_indicators(self) -> dict[str, dict]:
        """抓取所有 source=fred / source=akshare 的指标。

        Returns:
            {key: {"value": float|None, "date": str|None, "source_tag": "[live]"}}
            cn_us_spread 是 calc 类型，由 service 层用美10Y - 中10Y 计算，不在本方法处理。
        """
        result: dict[str, dict] = {}

        # FRED 指标（并发抓取）
        fred_specs = [s for s in INDICATOR_SPECS if s.get("source") == "fred"]
        fred_tasks = {s["key"]: self.fetch_fred_series(s["fred_id"]) for s in fred_specs}
        fred_results = await asyncio.gather(*fred_tasks.values(), return_exceptions=True)
        for (key, _task), res in zip(fred_tasks.items(), fred_results, strict=False):
            if isinstance(res, BaseException):
                logger.warning("FRED 指标 %s 抓取异常: %s", key, res)
                result[key] = {"value": None, "date": None, "source_tag": "[live]"}
                continue
            value, date = res
            result[key] = {"value": value, "date": date, "source_tag": "[live]"}

        # akshare 中国 10Y
        cn_value, cn_date = await self.fetch_cn_10y()
        result["cn_10y"] = {"value": cn_value, "date": cn_date, "source_tag": "[live]"}

        # 中证指数 科创50 PE-TTM
        kc_pe, kc_date = await self.fetch_kechuang_pe()
        result["kechuang_pe"] = {"value": kc_pe, "date": kc_date, "source_tag": "[live]"}

        return result
