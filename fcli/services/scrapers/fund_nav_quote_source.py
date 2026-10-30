"""基金净值数据源 (fund.eastmoney.com/pingzhongdata)。

fundgz 实时估值接口 2026-01 被监管全面下架后，场外开放式基金改用此接口
获取每日公布的单位净值(非实时)，表格中以「净值」状态列标注。
场内 ETF/LOF 不走此源，由 quote_service 路由到股票行情接口取实时价。
"""

import asyncio
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from ...core.config import Settings
from ...core.interfaces.source import QuoteSourceABC
from ...core.models import Asset, AssetType, DataKind, Market, Quote
from ...infra.http_client import HttpClient
from ...utils.logger import quote_logger as logger
from ...utils.time_util import now_for_market, utcnow

# pingzhongdata 是 JS 文件，Data_netWorthTrend 为净值历史数组
_NET_WORTH_RE = re.compile(r"var\s+Data_netWorthTrend\s*=\s*(\[.*?\]);", re.S)
_NAME_RE = re.compile(r'var\s+fS_name\s*=\s*"([^"]*)"')

_CN_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class NavPoint:
    """基准净值点(防重复计算后选取)。"""

    nav: float
    date: date  # CN 市场日期


class FundNavQuoteSource(QuoteSourceABC):
    """基金净值数据源 — 返回每日单位净值(非实时)。"""

    DATA_TYPE = "daily_nav"

    data_kinds = {DataKind.DAILY_NAV}

    def __init__(self, http_client: HttpClient, config: Settings):
        self._http_client = http_client
        self._config = config

    @property
    def name(self) -> str:
        return "fund_nav"

    async def supports(self, asset: Asset) -> bool:
        return asset.type == AssetType.FUND

    async def fetch_single(self, asset: Asset) -> Quote | None:
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)

        if not text or not isinstance(text, str):
            return None
        # 天天基金对无效代码返回 HTML 错误页(无 Data_netWorthTrend)
        if "Data_netWorthTrend" not in text:
            logger.debug(f"fund_nav: 无净值数据 {asset.code}")
            return None

        trend = self._parse_net_worth_trend(text)
        if not trend:
            return None

        latest = trend[-1]
        nav = latest.get("y")
        if nav is None:
            return None
        change = latest.get("equityReturn")
        ts_ms = latest.get("x")
        update_time = (
            datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc) if isinstance(ts_ms, int | float) else utcnow()
        )

        name_match = _NAME_RE.search(text)
        name = name_match.group(1) if name_match else asset.name

        return Quote(
            code=asset.code,
            name=name,
            price=float(nav),
            change_percent=float(change) if change is not None else 0.0,
            update_time=update_time,
            market=asset.market,
            type=asset.type,
            data_kind=DataKind.DAILY_NAV,
            extra={"data_type": self.DATA_TYPE},
        )

    def _parse_net_worth_trend(self, text: str) -> list[dict] | None:
        """从 pingzhongdata 文本解析 Data_netWorthTrend 数组。

        fetch_single 与 fetch_base_nav 共用此解析, DRY。
        """
        match = _NET_WORTH_RE.search(text)
        if not match:
            return None
        try:
            trend = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
        return trend if trend else None

    async def fetch_base_nav(self, asset: Asset) -> NavPoint | None:
        """取最新但「非今日(CN)」的单位净值, 作为估值基准。

        防重复计算: pingzhongdata 盘后可能已更新当日净值, 若直接用它作基准,
        会把「今日涨跌」在基准里算一遍、再在代理 ETF 涨跌里算一遍。
        故末条净值日 == CN 今日时, 退到倒数第二条。
        """
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)
        if not text or not isinstance(text, str):
            return None
        trend = self._parse_net_worth_trend(text)
        if not trend:
            return None

        today_cn = now_for_market(Market.CN).date()
        for item in reversed(trend):
            ts_ms = item.get("x")
            nav = item.get("y")
            if not isinstance(ts_ms, int | float) or nav is None:
                continue
            item_date = datetime.fromtimestamp(ts_ms / 1000, tz=_CN_TZ).date()
            if item_date < today_cn:
                return NavPoint(nav=float(nav), date=item_date)
        return None

    async def fetch_nav_history(self, asset: Asset, start_date: date | None = None) -> list[NavPoint]:
        """Fetch the full unit-NAV history for a fund.

        Dates from Eastmoney timestamps are converted in the CN market timezone. The optional
        start_date makes large fund histories cheaper to consume without changing source data.
        """
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)
        if not text or not isinstance(text, str):
            return []

        trend = self._parse_net_worth_trend(text)
        if not trend:
            return []

        history: list[NavPoint] = []
        for item in trend:
            ts_ms = item.get("x")
            nav = item.get("y")
            if not isinstance(ts_ms, int | float) or nav is None:
                continue
            nav_date = datetime.fromtimestamp(ts_ms / 1000, tz=_CN_TZ).date()
            if start_date and nav_date < start_date:
                continue
            history.append(NavPoint(nav=float(nav), date=nav_date))
        return history

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        results = await asyncio.gather(
            *[self.fetch_single(a) for a in assets],
            return_exceptions=True,
        )
        quotes: list[Quote] = []
        for asset, result in zip(assets, results, strict=True):
            if isinstance(result, Quote):
                quotes.append(result)
            elif isinstance(result, Exception):
                # R12: 失败必须显性化, 不能静默吞
                logger.warning(f"fund_nav fetch_single failed for {asset.code}: {result}")
        return quotes
