"""基金净值数据源 (fund.eastmoney.com/pingzhongdata)。

fundgz 实时估值接口 2026-01 被监管全面下架后，场外开放式基金改用此接口
获取每日公布的单位净值(非实时)，表格中以「净值」状态列标注。
场内 ETF/LOF 不走此源，由 quote_service 路由到股票行情接口取实时价。
"""

import asyncio
import json
import re
from datetime import datetime, timezone

from ...core.config import Settings
from ...core.interfaces.source import QuoteSourceABC
from ...core.models import Asset, Quote
from ...infra.http_client import HttpClient
from ...utils.logger import quote_logger as logger
from ...utils.time_util import utcnow

# pingzhongdata 是 JS 文件，Data_netWorthTrend 为净值历史数组
_NET_WORTH_RE = re.compile(r"var\s+Data_netWorthTrend\s*=\s*(\[.*?\]);", re.S)
_NAME_RE = re.compile(r'var\s+fS_name\s*=\s*"([^"]*)"')


class FundNavQuoteSource(QuoteSourceABC):
    """基金净值数据源 — 返回每日单位净值(非实时)。"""

    DATA_TYPE = "daily_nav"

    def __init__(self, http_client: HttpClient, config: Settings):
        self._http_client = http_client
        self._config = config

    @property
    def name(self) -> str:
        return "fund_nav"

    async def fetch_single(self, asset: Asset) -> Quote | None:
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)

        if not text or not isinstance(text, str):
            return None
        # 天天基金对无效代码返回 HTML 错误页(无 Data_netWorthTrend)
        if "Data_netWorthTrend" not in text:
            logger.debug(f"fund_nav: 无净值数据 {asset.code}")
            return None

        match = _NET_WORTH_RE.search(text)
        if not match:
            return None
        try:
            trend = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
        if not trend:
            return None

        latest = trend[-1]
        nav = latest.get("y")
        if nav is None:
            return None
        change = latest.get("equityReturn")
        ts_ms = latest.get("x")
        update_time = (
            datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            if isinstance(ts_ms, int | float)
            else utcnow()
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
            extra={"data_type": self.DATA_TYPE},
        )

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
