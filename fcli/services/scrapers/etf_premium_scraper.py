"""Scraper for ETF close-price/net-NAV premium history."""

from datetime import date

from fcli.core.code_mapper import code_mapper
from fcli.core.models.asset import Asset, Market
from fcli.core.models.etf_premium import ETFPremiumHistory

from .fund_nav_quote_source import FundNavQuoteSource


class ETFPremiumScraper:
    """Build ETF premium/discount records from Eastmoney daily klines and fund NAV history."""

    KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"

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

    async def _fetch_daily_close(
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
                "fqt": "1",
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
