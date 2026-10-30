"""Gold supply and demand quarterly data model (V5)."""

from pydantic import BaseModel, ConfigDict


class GoldSupplyDemand(BaseModel):
    """Gold supply/demand quarterly data（WGC 报告值；派生列不落库）."""

    model_config = ConfigDict(from_attributes=True)

    year: int
    quarter: int
    period: str = ""

    mine_production: float | None = None
    recycling: float | None = None
    net_hedging: float | None = None
    total_supply: float | None = None
    jewelry: float | None = None
    technology: float | None = None
    total_investment: float | None = None
    bars_coins: float | None = None
    etfs: float | None = None
    otc_investment: float | None = None
    central_banks: float | None = None
    total_demand: float | None = None

    def to_display_dict(self) -> dict:
        return {
            "period": self.period,
            "year": self.year,
            "quarter": self.quarter,
            "supply": {
                "mine_production": self.mine_production,
                "recycling": self.recycling,
                "net_hedging": self.net_hedging,
                "total": self.total_supply,
            },
            "demand": {
                "jewelry": self.jewelry,
                "technology": self.technology,
                "investment": {
                    "total": self.total_investment,
                    "bars_coins": self.bars_coins,
                    "etfs": self.etfs,
                    "otc": self.otc_investment,
                },
                "central_banks": self.central_banks,
                "total": self.total_demand,
            },
        }
