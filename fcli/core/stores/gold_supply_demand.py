"""Gold supply/demand store for quarterly data using flat table."""

from ..models.gold_supply_demand import GoldSupplyDemand
from .base import BaseStore


class GoldSupplyDemandStore(BaseStore[GoldSupplyDemand]):
    """Store for gold quarterly supply/demand data using flat table."""

    def _row_to_model(self, row) -> GoldSupplyDemand:
        d = dict(row)
        year = d.get("year", 0)
        quarter = d.get("quarter", 0)
        return GoldSupplyDemand(
            id=d.get("id"),
            year=year,
            quarter=quarter,
            period=f"{year} Q{quarter}",
            mine_production=float(d["mine_production"]) if d.get("mine_production") else None,
            recycling=float(d["recycling"]) if d.get("recycling") else None,
            net_hedging=float(d["net_hedging"]) if d.get("net_hedging") else None,
            total_supply=float(d["total_supply"]) if d.get("total_supply") else None,
            jewelry=float(d["jewelry"]) if d.get("jewelry") else None,
            technology=float(d["technology"]) if d.get("technology") else None,
            total_investment=float(d["total_investment"]) if d.get("total_investment") else None,
            bars_coins=float(d["bars_coins"]) if d.get("bars_coins") else None,
            etfs=float(d["etfs"]) if d.get("etfs") else None,
            otc_investment=float(d["otc_investment"]) if d.get("otc_investment") else None,
            central_banks=float(d["central_banks"]) if d.get("central_banks") else None,
            total_demand=float(d["total_demand"]) if d.get("total_demand") else None,
            supply_demand_balance=float(d["supply_demand_balance"]) if d.get("supply_demand_balance") else None,
            price_avg_usd=float(d["price_avg_usd"]) if d.get("price_avg_usd") else None,
            data_source=d.get("data_source") or "WGC",
        )

    async def save_quarterly(self, data: GoldSupplyDemand) -> bool:
        return await self._safe_execute(
            """
            INSERT INTO gold_supply_demand (
                year, quarter,
                mine_production, recycling, net_hedging, total_supply,
                jewelry, technology, total_investment, bars_coins, etfs,
                otc_investment, central_banks, total_demand,
                supply_demand_balance, price_avg_usd,
                data_source
            ) VALUES (
                $1, $2,
                $3, $4, $5, $6,
                $7, $8, $9, $10, $11,
                $12, $13, $14,
                $15, $16,
                $17
            )
            ON CONFLICT (year, quarter) DO UPDATE SET
                mine_production = EXCLUDED.mine_production,
                recycling = EXCLUDED.recycling,
                net_hedging = EXCLUDED.net_hedging,
                total_supply = EXCLUDED.total_supply,
                jewelry = EXCLUDED.jewelry,
                technology = EXCLUDED.technology,
                total_investment = EXCLUDED.total_investment,
                bars_coins = EXCLUDED.bars_coins,
                etfs = EXCLUDED.etfs,
                otc_investment = EXCLUDED.otc_investment,
                central_banks = EXCLUDED.central_banks,
                total_demand = EXCLUDED.total_demand,
                supply_demand_balance = EXCLUDED.supply_demand_balance,
                price_avg_usd = EXCLUDED.price_avg_usd,
                data_source = EXCLUDED.data_source
            """,
            data.year,
            data.quarter,
            data.mine_production,
            data.recycling,
            data.net_hedging,
            data.total_supply,
            data.jewelry,
            data.technology,
            data.total_investment,
            data.bars_coins,
            data.etfs,
            data.otc_investment,
            data.central_banks,
            data.total_demand,
            data.supply_demand_balance,
            data.price_avg_usd,
            data.data_source or "WGC",
            error_msg=f"Failed to save gold supply/demand {data.year}Q{data.quarter}",
        )

    async def get_by_quarter(self, year: int, quarter: int) -> GoldSupplyDemand | None:
        return await self._fetch_one(
            "SELECT * FROM gold_supply_demand WHERE year = $1 AND quarter = $2",
            year,
            quarter,
        )

    async def get_latest(self) -> GoldSupplyDemand | None:
        return await self._fetch_one(
            "SELECT * FROM gold_supply_demand ORDER BY year DESC, quarter DESC LIMIT 1"
        )

    async def get_history(self, limit: int = 8) -> list[GoldSupplyDemand]:
        return await self._fetch_all(
            "SELECT * FROM gold_supply_demand ORDER BY year DESC, quarter DESC LIMIT $1",
            limit,
        )


gold_supply_demand_store = GoldSupplyDemandStore()
