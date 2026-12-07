"""自选资产价格/净值历史域：自动记录 + 回填（原 service/store 合并）。"""

from __future__ import annotations

from datetime import date

from fcli import db
from fcli.codemap import code_mapper
from fcli.logger import get_logger
from fcli.models import Asset, AssetPricePoint, AssetType, DataKind, Quote
from fcli.times import now_for_market

_INSERT_IGNORE_SQL = """
    INSERT OR IGNORE INTO asset_price_history (code, trade_date, price, data_kind, source)
    VALUES (?, ?, ?, ?, ?)
"""

_UPSERT_SQL = """
    INSERT INTO asset_price_history (code, trade_date, price, data_kind, source)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT (code, trade_date) DO UPDATE SET
        price     = excluded.price,
        data_kind = excluded.data_kind,
        source    = excluded.source
"""

logger = get_logger(__name__)


def _incremental_starts(
    latest_by_source: dict[str, date] | None, since: date | None
) -> tuple[date | None, date | None]:
    """增量回填的每只代码起点 → (K 线路径, 净值路径)。

    净值路径（含 K 线失败后的净值回退）：本地库有权威行就从最新一条那天（含）起，没有则 since。
    K 线路径：行里只有 K 线来源才增量；混了净值来源（被净值回退写过）或没有行 → since（全量），
    让 K 线把净值写过的收盘价盖回去——不然增量只补最新几天，那些行一直是错的。
    """
    if not latest_by_source:
        return since, since
    nav_start = max(latest_by_source.values())
    kline_start = latest_by_source.get("kline") if set(latest_by_source) == {"kline"} else since
    return kline_start, nav_start


class AssetHistoryService:
    """自选资产历史序列记录器."""

    def __init__(
        self,
        store: AssetPriceHistoryStore,
        fund_nav_source: FundNavQuoteSource,
        kline_scraper: ETFPremiumScraper,
    ):
        self._store = store
        self._fund_nav_source = fund_nav_source
        self._kline_scraper = kline_scraper

    async def get_series(self, code: str) -> list[AssetPricePoint]:
        """单资产价格/净值序列（百分位/分析公共入口，委托 store）。"""
        return await self._store.get_history(code)

    async def record_from_quotes(self, quotes: list[Quote]) -> int:
        """行情快照落库：返回写入点数（0 = 无可记录）。"""
        points: list[AssetPricePoint] = []
        for q in quotes:
            if q.price <= 0:
                continue
            # 交易日按资产所属市场时区取（美股夜盘不落北京日期）
            today = now_for_market(q.market).date()
            if q.data_kind is DataKind.DAILY_NAV:
                points.append(
                    AssetPricePoint(code=q.code, trade_date=today, price=q.price, data_kind="nav", source="quote")
                )
            elif q.data_kind is DataKind.REALTIME:
                points.append(
                    AssetPricePoint(code=q.code, trade_date=today, price=q.price, data_kind="close", source="quote")
                )
            # ESTIMATE 不入库：估值非净值，污染分析序列
        if not points:
            return 0
        return await self._store.insert_ignore_batch(points)

    async def backfill(
        self, assets: list[Asset], since: date | None = None, *, incremental: bool = False
    ) -> dict[str, int]:
        """回填：返回 {code: 落库行数}，失败为 -1（R12 显性化，单只失败不阻塞）。

        incremental=True 时每只只补本地库之后的数据，起点规则见 _incremental_starts。
        """
        latest = await self._store.latest_authoritative_dates([a.code for a in assets]) if incremental else {}
        result: dict[str, int] = {}
        for asset in assets:
            kline_start, nav_start = _incremental_starts(latest.get(asset.code), since)
            try:
                if asset.type == AssetType.FUND and not code_mapper.is_likely_listed(asset.code):
                    result[asset.code] = await self._backfill_nav(asset, nav_start)
                else:
                    result[asset.code] = await self._backfill_kline(asset, kline_start)
            except Exception as e:
                # 163806 类边界：场内段代码实为场外基金 → K 线无数据，回退净值源
                if asset.type == AssetType.FUND:
                    logger.warning(f"kline backfill failed for {asset.code} ({e}); retry via nav history")
                    try:
                        result[asset.code] = await self._backfill_nav(asset, nav_start)
                        continue
                    except Exception as e2:
                        e = e2
                logger.warning(f"backfill failed for {asset.code}: {e}")
                result[asset.code] = -1
        return result

    async def _backfill_nav(self, asset: Asset, since: date | None) -> int:
        history = await self._fund_nav_source.fetch_nav_history(asset, start_date=since)
        points = [
            AssetPricePoint(code=asset.code, trade_date=p.date, price=p.nav, data_kind="nav", source="pingzhongdata")
            for p in history
            if p.nav > 0
        ]
        return await self._store.upsert_batch(points)

    async def _backfill_kline(self, asset: Asset, since: date | None) -> int:
        begin = since or date(date.today().year - 3, 1, 1)
        _name, prices = await self._kline_scraper.fetch_daily_close(asset.code, asset, begin, date.today())
        points = [
            AssetPricePoint(code=asset.code, trade_date=d, price=p, data_kind="close", source="kline")
            for d, p in sorted(prices.items())
            if p > 0
        ]
        return await self._store.upsert_batch(points)

    async def summary(self, codes: list[str]) -> list[dict]:
        """每只资产的行数与日期范围。"""
        return await self._store.get_summary(codes)


# ── AssetPriceHistoryStore（原 core/stores/asset_price_history.py）──


class AssetPriceHistoryStore:
    """asset_price_history 单表 upsert + 查询（SQLite；db.init 自动建表）."""

    @staticmethod
    def _row_to_model(row: dict) -> AssetPricePoint:
        return AssetPricePoint(
            code=row["code"],
            trade_date=date.fromisoformat(str(row["trade_date"])),
            price=float(row["price"]),
            data_kind=row["data_kind"],
            source=row.get("source") or "",
        )

    async def upsert_batch(self, points: list[AssetPricePoint]) -> int:
        """批量 upsert（同 code 同日覆盖）；返回写入行数。失败返回 0（R12 由调用方 warning）。"""
        if not points:
            return 0
        args_list = [(p.code, p.trade_date.isoformat(), p.price, p.data_kind, p.source) for p in points]
        try:
            return await db.execute_many(_UPSERT_SQL, args_list)
        except Exception as exc:
            logger.error(f"Failed to upsert {len(points)} price points: {exc}")
            return 0

    async def get_series(self, code: str) -> list[AssetPricePoint]:
        """单资产价格/净值序列（百分位/分析用公共入口）。"""
        return await self.get_history(code)

    async def insert_ignore_batch(self, points: list[AssetPricePoint]) -> int:
        """只补洞不覆盖（盘中快照专用；权威收盘价由 backfill 的 upsert 写入）。"""
        if not points:
            return 0
        try:
            return await db.execute_many(
                _INSERT_IGNORE_SQL,
                [(p.code, p.trade_date.isoformat(), p.price, p.data_kind, p.source) for p in points],
            )
        except Exception as exc:
            logger.error(f"Failed to snapshot {len(points)} price points: {exc}")
            return 0

    async def get_history(self, code: str, since: date | None = None) -> list[AssetPricePoint]:
        if since:
            rows = await db.fetch_all(
                "SELECT * FROM asset_price_history WHERE code = ? AND trade_date >= ? ORDER BY trade_date",
                code,
                since.isoformat(),
            )
        else:
            rows = await db.fetch_all(
                "SELECT * FROM asset_price_history WHERE code = ? ORDER BY trade_date",
                code,
            )
        return [self._row_to_model(r) for r in rows]

    async def get_summary(self, codes: list[str]) -> list[dict]:
        """每只资产的行数与日期范围（命令输出用）。"""
        if not codes:
            return []
        placeholders = ", ".join("?" for _ in codes)
        return await db.fetch_all(
            f"""
            SELECT code, COUNT(*) AS n, MIN(trade_date) AS first_date, MAX(trade_date) AS last_date
            FROM asset_price_history
            WHERE code IN ({placeholders})
            GROUP BY code
            """,
            *codes,
        )

    async def latest_authoritative_dates(self, codes: list[str]) -> dict[str, dict[str, date]]:
        """每只代码各权威来源（K 线/净值源）最新一条数据的日期：{code: {source: 日期}}。

        行情快照行（source='quote'）不算；没有权威数据的代码不在返回里（调用方退回全量起点）。
        """
        if not codes:
            return {}
        placeholders = ", ".join("?" for _ in codes)
        rows = await db.fetch_all(
            f"""
            SELECT code, source, MAX(trade_date) AS last_date
            FROM asset_price_history
            WHERE code IN ({placeholders}) AND source != 'quote'
            GROUP BY code, source
            """,
            *codes,
        )
        latest: dict[str, dict[str, date]] = {}
        for r in rows:
            latest.setdefault(r["code"], {})[r["source"]] = date.fromisoformat(str(r["last_date"]))
        return latest


# ── 模块级单例 ──
from fcli.http import http_client  # noqa: E402
from fcli.kline import ETFPremiumScraper  # noqa: E402
from fcli.premium import premium_service  # noqa: E402
from fcli.sources.fund_nav import FundNavQuoteSource  # noqa: E402

history_service = AssetHistoryService(
    store=AssetPriceHistoryStore(),
    fund_nav_source=FundNavQuoteSource(http_client=http_client),
    kline_scraper=premium_service.scraper,
)
