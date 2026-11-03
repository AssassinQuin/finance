"""Scraper for ETF close-price/net-NAV premium history."""

from datetime import date

from fcli.core.code_mapper import code_mapper
from fcli.core.models.asset import Asset, Market
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.utils.logger import get_logger

from .fund_nav_quote_source import FundNavQuoteSource

logger = get_logger(__name__)


class ETFPremiumScraper:
    """Build ETF premium/discount records from daily klines and fund NAV history.

    K 线双源：东财（主）→ 腾讯 fqkline（回退，东财限流/拒绝时自动切换）。
    一律取不复权收盘价对齐真实净值（前复权在有分红时会使溢价率失真）。
    """

    KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"

    def __init__(self, http_client, fund_nav_source: FundNavQuoteSource):
        self._http_client = http_client
        self._fund_nav_source = fund_nav_source

    async def fetch_history(
        self,
        code: str,
        start_date: date | None = None,
        asset: Asset | None = None,
    ) -> list[ETFPremiumHistory]:
        """Fetch and align daily close prices with same-day unit NAV values."""
        fund_asset = asset or self._build_asset(code)
        end_date = date.today()
        begin_date = start_date or date(end_date.year, 1, 1)
        kline_name, prices = await self._fetch_daily_close(code, fund_asset, begin_date, end_date)
        nav_history = await self._fund_nav_source.fetch_nav_history(fund_asset, start_date=begin_date)
        nav_by_date = {item.date: item.nav for item in nav_history}

        records: list[ETFPremiumHistory] = []
        for trade_date, close_price in sorted(prices.items()):
            nav = nav_by_date.get(trade_date)
            if nav is None or nav <= 0 or close_price <= 0:
                continue
            records.append(
                ETFPremiumHistory(
                    etf_code=code,
                    etf_name=kline_name or fund_asset.name,
                    trade_date=trade_date,
                    close_price=close_price,
                    nav=nav,
                    premium_rate=round((close_price / nav - 1) * 100, 6),
                )
            )
        return records

    async def fetch_daily_close(
        self,
        code: str,
        asset: Asset,
        begin_date: date,
        end_date: date,
    ) -> tuple[str, dict[date, float]]:
        """日 K 收盘价（公共入口：资产历史回填复用）。东财→腾讯双源。"""
        return await self._fetch_daily_close(code, asset, begin_date, end_date)

    async def _fetch_daily_close(
        self,
        code: str,
        asset: Asset,
        begin_date: date,
        end_date: date,
    ) -> tuple[str, dict[date, float]]:
        try:
            return await self._fetch_daily_close_eastmoney(code, asset, begin_date, end_date)
        except Exception as exc:
            # 东财限流/拒绝 → 腾讯回退（R12：留痕不静默）
            logger.warning(f"eastmoney kline failed for {code} ({exc}); falling back to tencent")
            return await self._fetch_daily_close_tencent(code, asset, begin_date, end_date)

    async def _fetch_daily_close_eastmoney(
        self,
        code: str,
        asset: Asset,
        begin_date: date,
        end_date: date,
    ) -> tuple[str, dict[date, float]]:
        secid = code_mapper.to_eastmoney_secid(asset.api_code, asset.market)
        data = await self._http_client.fetch(
            self.KLINE_URL,
            params={
                "secid": secid,
                "fields1": "f1,f2,f3",
                "fields2": "f51,f53",
                "klt": "101",
                "fqt": "0",  # 不复权：对齐真实净值
                "beg": begin_date.strftime("%Y%m%d"),
                "end": end_date.strftime("%Y%m%d"),
            },
        )
        if not isinstance(data, dict) or data.get("rc") != 0 or not isinstance(data.get("data"), dict):
            raise RuntimeError(f"Eastmoney kline response invalid for {code}")

        payload = data["data"]
        name = str(payload.get("name") or "")
        prices: dict[date, float] = {}
        for row in payload.get("klines", []):
            parts = str(row).split(",")
            if len(parts) < 2:
                continue
            try:
                trade_date = date.fromisoformat(parts[0])
                close_price = float(parts[1])
            except ValueError as exc:
                raise RuntimeError(f"Eastmoney kline row invalid for {code}: {row}") from exc
            prices[trade_date] = close_price
        return name, prices

    async def _fetch_daily_close_tencent(
        self,
        code: str,
        asset: Asset,
        begin_date: date,
        end_date: date,
    ) -> tuple[str, dict[date, float]]:
        """腾讯 fqkline 日 K（不复权，条数上限 1200 覆盖 5 年）。"""
        symbol = self._tencent_symbol(asset)
        param = f"{symbol},day,{begin_date.isoformat()},{end_date.isoformat()},1200,"  # 末段留空 = 不复权
        data = await self._http_client.fetch(self.TENCENT_KLINE_URL, params={"param": param})
        if not isinstance(data, dict) or data.get("code") != 0:
            raise RuntimeError(f"Tencent kline response invalid for {code}")
        per_symbol = (data.get("data") or {}).get(symbol) or {}
        rows = per_symbol.get("day") or []
        name = code  # 腾讯响应不含简洁名，名称由 NAV 对齐记录回填
        prices: dict[date, float] = {}
        for row in rows:
            # [date, open, close, high, low, volume]
            if not isinstance(row, list) or len(row) < 3:
                continue
            try:
                trade_date = date.fromisoformat(str(row[0]))
                close_price = float(row[2])
            except ValueError:
                continue
            if close_price > 0:
                prices[trade_date] = close_price
        if not prices:
            raise RuntimeError(f"Tencent kline empty for {code}")
        return name, prices

    @staticmethod
    def _tencent_symbol(asset: Asset) -> str:
        """Asset → 腾讯代码（sz159612 / sh510300）。"""
        market = code_mapper.infer_market(asset.code) or asset.market
        prefix = "sh" if market in (Market.CN,) and str(asset.code).startswith(("5", "6")) else "sz"
        return f"{prefix}{asset.code}"

    @staticmethod
    def _build_asset(code: str) -> Asset:
        market = code_mapper.infer_market(code) or Market.CN
        return Asset(
            code=code,
            api_code=code,
            name=code,
            market=market,
            type=code_mapper.infer_type(code),
        )


async def gather_premium_history(
    scraper: ETFPremiumScraper,
    codes: list[str],
    start_date: date | None,
) -> list[ETFPremiumHistory]:
    """Fetch ETF histories sequentially to avoid source rate limits."""
    records: list[ETFPremiumHistory] = []
    for code in codes:
        try:
            records.extend(await scraper.fetch_history(code, start_date=start_date))
        except Exception as exc:
            raise RuntimeError(f"{code}: {exc}") from exc
    return records
