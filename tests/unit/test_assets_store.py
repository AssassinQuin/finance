"""AssetsStore smoke tests（V5：assets 表，吸收原 asset_master + funds）。

覆盖：
- search 基础功能（精确 code + 模糊 name + 类型优先级）
- upsert + idempotent
- get / pk 三元组
- get_fund（CN FUND 三元组查询）
- get_last_fund_update_time（只认 source='fund-update' 的 FUND 行）

DB 真实 PostgreSQL（pg_trgm similarity 无法 mock）。
"""

from __future__ import annotations

from datetime import datetime

import pytest
import pytest_asyncio

from fcli.core.database import Database
from fcli.core.models import AssetMaster
from fcli.core.models.base import AssetType, Market
from fcli.core.stores.asset import AssetsStore

# assets 表的幂等 DDL（与 data/migrations/20261030_01_schema_v5_rebuild.sql 一致；
# 不直接执行迁移文件——它含 DROP，不能在 fixture 里反复跑）
_ASSETS_DDL = [
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    """
    CREATE TABLE IF NOT EXISTS assets (
        code        TEXT NOT NULL,
        market      TEXT NOT NULL,
        asset_type  TEXT NOT NULL,
        name        TEXT NOT NULL,
        extra       JSONB DEFAULT '{}'::jsonb,
        source      TEXT,
        updated_at  TIMESTAMPTZ DEFAULT NOW(),
        PRIMARY KEY (code, market, asset_type)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_assets_name_trgm ON assets USING gin (name gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS idx_assets_code_trgm ON assets USING gin (code gin_trgm_ops)",
    "CREATE INDEX IF NOT EXISTS idx_assets_market_type ON assets (market, asset_type)",
]


async def _ensure_schema() -> None:
    pool = Database.get_pool()
    if pool is None:
        pytest.skip("DB pool unavailable")
    async with pool.acquire() as conn:
        for stmt in _ASSETS_DDL:
            await conn.execute(stmt)


async def _clear_tables() -> None:
    pool = Database.get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("TRUNCATE TABLE assets CASCADE;")


@pytest_asyncio.fixture(loop_scope="session")
async def assets_store_setup(db_setup):
    """Session-loop 绑定的 store fixture。每个测试自己清表。"""
    await _ensure_schema()
    yield AssetsStore()


def _asset(
    code: str,
    name: str,
    asset_type: AssetType,
    market: Market,
    source: str = "test",
    updated_at: datetime | None = None,
) -> AssetMaster:
    return AssetMaster(
        code=code,
        name=name,
        asset_type=asset_type,
        market=market,
        source=source,
        extra={},
        updated_at=updated_at or datetime(2026, 10, 30, 0, 0, 0),
    )


@pytest.mark.asyncio(loop_scope="session")
class TestAssetsStoreSmoke:
    """Smoke tests：每个测试自己 TRUNCATE 后再操作。"""

    async def test_search_exact_code(self, assets_store_setup):
        """精确 code 匹配返回结果。"""
        store = assets_store_setup
        await _clear_tables()
        await store.upsert_batch(
            [
                _asset("600519", "贵州茅台", AssetType.STOCK, Market.CN),
                _asset("600520", "茅台集团", AssetType.STOCK, Market.CN),
            ]
        )
        results = await store.search("600519", limit=10)
        assert len(results) >= 1
        assert results[0].code == "600519"

    async def test_search_stock_before_index(self, assets_store_setup):
        """同分时 STOCK > INDEX > FUND。"""
        store = assets_store_setup
        await _clear_tables()
        await store.upsert_batch(
            [
                _asset("XYZ", "TestFund", AssetType.FUND, Market.CN),
                _asset("XYZ", "TestStock", AssetType.STOCK, Market.CN),
                _asset("XYZ", "TestIndex", AssetType.INDEX, Market.CN),
            ]
        )
        results = await store.search("XYZ", limit=10)
        # 三条都查到
        assert len(results) == 3
        # STOCK 排首位
        assert results[0].asset_type == AssetType.STOCK

    async def test_upsert_idempotent(self, assets_store_setup):
        """同 PK 重复 upsert 不重复。"""
        store = assets_store_setup
        await _clear_tables()
        asset = _asset("600519", "贵州茅台", AssetType.STOCK, Market.CN)
        await store.upsert(asset)
        await store.upsert(asset)
        rows = await Database.fetch_all("SELECT COUNT(*) AS n FROM assets")
        assert rows[0]["n"] == 1

    async def test_get_returns_none_for_missing(self, assets_store_setup):
        """未命中返回 None。"""
        store = assets_store_setup
        await _clear_tables()
        result = await store.get("NONEXIST", Market.CN, AssetType.STOCK)
        assert result is None

    async def test_pk_three_tuple(self, assets_store_setup):
        """同 code 不同 type 各占一行。"""
        store = assets_store_setup
        await _clear_tables()
        await store.upsert_batch(
            [
                _asset("510300", "沪深300ETF", AssetType.FUND, Market.CN),
                _asset("510300", "沪深300指数", AssetType.INDEX, Market.CN),
            ]
        )
        fund = await store.get("510300", Market.CN, AssetType.FUND)
        index = await store.get("510300", Market.CN, AssetType.INDEX)
        assert fund is not None and fund.name == "沪深300ETF"
        assert index is not None and index.name == "沪深300指数"

    async def test_get_fund_returns_cn_fund_row(self, assets_store_setup):
        """get_fund 命中 (code, CN, FUND) 三元组。"""
        store = assets_store_setup
        await _clear_tables()
        await store.upsert_batch(
            [
                _asset("510300", "沪深300ETF", AssetType.FUND, Market.CN),
                _asset("510300", "沪深300指数", AssetType.INDEX, Market.CN),
            ]
        )
        fund = await store.get_fund("510300")
        assert fund is not None
        assert fund.asset_type == AssetType.FUND
        assert fund.name == "沪深300ETF"

    async def test_last_fund_update_time_ignores_other_sources(self, assets_store_setup):
        """get_last_fund_update_time 只统计 source='fund-update' 的 FUND 行。"""
        store = assets_store_setup
        await _clear_tables()
        await store.upsert_batch(
            [
                _asset("510300", "沪深300ETF", AssetType.FUND, Market.CN, source="fund-update"),
                _asset(
                    "600519",
                    "贵州茅台",
                    AssetType.STOCK,
                    Market.CN,
                    source="fund-update",
                    updated_at=datetime(2026, 10, 29, 0, 0, 0),
                ),
                # suggest 回写的 FUND 行时间戳最新，但不应推进月度刷新判断
                _asset(
                    "159915",
                    "创业板ETF",
                    AssetType.FUND,
                    Market.CN,
                    source="eastmoney",
                    updated_at=datetime(2026, 10, 31, 12, 0, 0),
                ),
            ]
        )
        last = await store.get_last_fund_update_time()
        assert last is not None
        # MAX 只落在 fund-update 的 FUND 行（510300 @ 10-30），不是全局最新（159915 @ 10-31）
        rows = await Database.fetch_all("SELECT code FROM assets WHERE updated_at = $1", last)
        codes = {r["code"] for r in rows}
        assert codes == {"510300"}
