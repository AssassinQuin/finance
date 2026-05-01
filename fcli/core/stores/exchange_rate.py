"""Exchange rate store - flat table implementation."""

from ...utils.time_util import utcnow
from ..models import ExchangeRate
from .base import BaseStore


class ExchangeRateStore(BaseStore[ExchangeRate]):
    """Store for exchange rate data using flat fx_rates table.

    Schema: id, base_currency, quote_currency, rate, fetched_at
    UNIQUE(base_currency, quote_currency) — only stores latest rate per pair.
    """

    def _row_to_model(self, row) -> ExchangeRate:
        d = dict(row)
        return ExchangeRate(
            base_currency=d["base_currency"],
            quote_currency=d["quote_currency"],
            rate=float(d["rate"]),
            update_time=d["fetched_at"],
        )

    async def save(self, rate: ExchangeRate) -> bool:
        return await self._safe_execute(
            """
            INSERT INTO fx_rates (base_currency, quote_currency, rate, fetched_at)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (base_currency, quote_currency) DO UPDATE SET
                rate = EXCLUDED.rate,
                fetched_at = EXCLUDED.fetched_at
            """,
            rate.base_currency.upper(),
            rate.quote_currency.upper(),
            rate.rate,
            utcnow(),
            error_msg=f"Failed to save exchange rate {rate.base_currency}/{rate.quote_currency}",
        )

    async def get_latest(self, base_currency: str, quote_currency: str) -> ExchangeRate | None:
        return await self._fetch_one(
            """
            SELECT base_currency, quote_currency, rate, fetched_at
            FROM fx_rates
            WHERE base_currency = $1 AND quote_currency = $2
            """,
            base_currency.upper(),
            quote_currency.upper(),
        )

    async def get_all_for_base(self, base_currency: str) -> list[ExchangeRate]:
        return await self._fetch_all(
            """
            SELECT base_currency, quote_currency, rate, fetched_at
            FROM fx_rates
            WHERE base_currency = $1
            ORDER BY quote_currency
            """,
            base_currency.upper(),
        )


exchange_rate_store = ExchangeRateStore()
