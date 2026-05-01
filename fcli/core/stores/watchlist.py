import json

from ...utils.time_util import utcnow
from ..database import Database
from ..models import Asset, AssetType, Market, WatchlistAssetDB
from .base import BaseStore

_SELECT_SQL = "SELECT code, name, market, type, extra, added_at FROM watchlist_assets"


class WatchlistAssetStore(BaseStore[WatchlistAssetDB]):
    def _row_to_model(self, row) -> WatchlistAssetDB:
        d = dict(row)
        extra_data = d.get("extra")
        if isinstance(extra_data, str):
            extra_data = json.loads(extra_data)
        elif extra_data is None:
            extra_data = {}

        market_val = d.get("market", "")
        type_val = d.get("type", "")
        return WatchlistAssetDB(
            code=d.get("code", ""),
            name=d.get("name", ""),
            market=Market(market_val) if market_val else Market.CN,
            type=AssetType(type_val) if type_val else AssetType.STOCK,
            extra=extra_data,
            added_at=d.get("added_at"),
        )

    def _db_to_asset(self, db_asset: WatchlistAssetDB) -> Asset:
        return Asset(
            code=db_asset.code,
            api_code=db_asset.extra.get("api_code", db_asset.code),
            name=db_asset.name,
            market=db_asset.market,
            type=db_asset.type,
            added_at=db_asset.added_at or utcnow(),
            extra=db_asset.extra,
        )

    async def get_all_active(self) -> list[WatchlistAssetDB]:
        return await self._fetch_all(f"{_SELECT_SQL} ORDER BY added_at")

    async def get_by_code(self, code: str) -> WatchlistAssetDB | None:
        return await self._fetch_one(f"{_SELECT_SQL} WHERE code = $1", code)

    async def add(self, asset: Asset) -> bool:
        extra = dict(asset.extra) if asset.extra else {}
        extra["api_code"] = asset.api_code
        return await self._safe_execute(
            """
            INSERT INTO watchlist_assets (code, name, market, type, extra, added_at)
            VALUES ($1, $2, $3, $4, $5, $6)
            ON CONFLICT (code) DO UPDATE SET
                name = EXCLUDED.name,
                market = EXCLUDED.market,
                type = EXCLUDED.type,
                extra = EXCLUDED.extra
            """,
            asset.code,
            asset.name,
            asset.market.value,
            asset.type.value,
            json.dumps(extra),
            asset.added_at or utcnow(),
        )

    async def remove(self, code: str) -> bool:
        if not Database.is_enabled():
            return False
        result = await Database.execute("DELETE FROM watchlist_assets WHERE code = $1", code)
        return result != "DELETE 0"

    async def hard_delete(self, code: str) -> bool:
        return await self.remove(code)

    async def get_assets(self) -> list[Asset]:
        db_assets = await self.get_all_active()
        return [self._db_to_asset(db_asset) for db_asset in db_assets]

    async def clear_all(self) -> int:
        if not Database.is_enabled():
            return 0
        result = await Database.execute("DELETE FROM watchlist_assets")
        try:
            return int(result.split()[-1])
        except (ValueError, IndexError):
            return 0


watchlist_asset_store = WatchlistAssetStore()
