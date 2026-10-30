"""易天富盘中估算估值源（2026-10-30 调研实测接入）.

接口：GET /fundcode/getfundguzhi?fundcode={code}，免登录，返回单条估算记录。
非官方接口：validate 失败自动落链到 fund_nav（fundgz 之死的教训内建）。

实测字段（2026-10-30）：gzprice=估算净值、gzzf=估算涨幅%、gzdate/gztime=
估值时点、pld=偏离度（盘后才有值，盘中为 "---"）、gzrisk_level/using_alt_estimate/
strategy_type_name=溯源元数据。盘中未公布字段值为字符串 "---"。
"""

import asyncio
from datetime import date, datetime

from ...core.config import Settings
from ...core.interfaces.source import QuoteSourceABC
from ...core.models import Asset, AssetType, DataKind, Quote
from ...infra.http_client import HttpClient
from ...utils.logger import quote_logger as logger

_STALE_DAYS = 10


def _parse_positive_float(value) -> float | None:
    try:
        f = float(value)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None  # "---" 等哨兵值


def _parse_float(value) -> float | None:
    """带符号浮点解析（涨幅可为负，"---" 哨兵返回 None）。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Etf88EstimateSource(QuoteSourceABC):
    """易天富估算估值源（场外基金盘中估算，data_kind=ESTIMATE）。"""

    data_kinds = {DataKind.ESTIMATE}

    def __init__(self, http_client: HttpClient, config: Settings):
        self._http_client = http_client
        self._config = config

    @property
    def name(self) -> str:
        return "etf88"

    async def supports(self, asset: Asset) -> bool:
        return asset.type == AssetType.FUND

    async def fetch_single(self, asset: Asset) -> Quote | None:
        url = self._config.datasource.etf88.guzhi_url
        data = await self._http_client.fetch(url, params={"fundcode": asset.code})

        if not isinstance(data, dict) or data.get("successcode") != 1:
            return None
        records = data.get("data") or []
        if not records:
            return None
        # 严格按 fundcode 匹配：不得把其他基金的估值安到请求资产上
        item = next((r for r in records if r.get("fundcode") == asset.code), None)
        if item is None:
            return None

        price = _parse_positive_float(item.get("gzprice"))
        gzdate = item.get("gzdate", "")
        gztime = item.get("gztime", "00:00")
        if price is None or not gzdate:
            return None
        try:
            estimated_at = datetime.strptime(f"{gzdate} {gztime}", "%Y-%m-%d %H:%M")
        except ValueError:
            return None
        if (date.today() - estimated_at.date()).days > _STALE_DAYS:
            return None

        change = _parse_float(item.get("gzzf"))
        return Quote(
            code=asset.code,
            name=item.get("fundname") or asset.name,
            price=price,
            change_percent=change if change is not None else 0.0,
            update_time=estimated_at,
            market=asset.market,
            type=asset.type,
            data_kind=DataKind.ESTIMATE,
            extra={
                "deviation": item.get("pld"),  # 偏离度（盘后才有值）
                "risk_level": item.get("gzrisk_level"),
                "alt_model": bool(item.get("using_alt_estimate")),
                "strategy": item.get("strategy_type_name"),
                "estimate_date": gzdate,
            },
        )

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        results = await asyncio.gather(
            *[self.fetch_single(a) for a in assets],
            return_exceptions=True,
        )
        quotes: list[Quote] = []
        for asset, r in zip(assets, results, strict=True):
            if isinstance(r, Quote):
                quotes.append(r)
            elif isinstance(r, Exception):
                logger.warning(f"etf88 fetch_single failed for {asset.code}: {r}")
        return quotes
