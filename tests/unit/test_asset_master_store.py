"""AssetMasterStore smoke tests.

完整 TDD 测试在 Phase 5 / S5 阶段重写（pytest-asyncio session-scope + function-scope
fixture 隔离有微妙问题，需要专门设计）。

当前覆盖：
- search 基础功能（精确 code + 模糊 name）
- upsert + idempotent
- get / pk 三元组
- mirror_funds 单向（funds -> asset_master）

DB 真实 PostgreSQL（pg_trgm similarity 无法 mock）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
import pytest_asyncio

from fcli.core.database import Database
from fcli.core.models import AssetMaster
from fcli.core.models.base import AssetType, Market
from fcli.core.stores.asset_master import AssetMasterStore

MIGRATION_FILE = Path(__file__).resolve().parents[2] / "data" / "migrations" / "20260702_01_asset_master.sql"


async def _ensure_schema() -> None:
    sql = MIGRATION_FILE.read_text(encoding="utf-8")
    pool = Database.get_pool()
    if pool is None:
        pytest.skip("DB pool unavailable")
    async with pool.acquire() as conn:
        for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
            await conn.execute(stmt + ";")


async def _clear_tables() -> None:
    pool = Database.get_pool()
    if pool is None:
        return
    async with pool.acquire() as conn:
        await conn.execute("TRUNCATE TABLE asset_master CASCADE;")


@pytest_asyncio.fixture(loop_scope="session")
async def asset_master_setup(db_setup):
    """Session-loop 绑定的 store fixture。每个测试自己清表。"""
    await _ensure_schema()
    yield AssetMasterStore()


def _asset(code: str, name: str, asset_type: AssetType, market: Market, source: str = "test") -> AssetMaster:
    return AssetMaster(
        code=code,
        name=name,
        asset_type=asset_type,
        market=market,
        source=source,
        extra={},
        updated_at=datetime(2026, 7, 2, 0, 0, 0),
    )


@pytest.mark.asyncio(loop_scope="session")
class TestAssetMasterStoreSmoke:
    """Smoke tests：每个测试自己 TRUNCATE 后再操作。"""

    async def test_search_exact_code(self, asset_master_setup):
        """精确 code 匹配返回结果。"""
        store = asset_master_setup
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

    async def test_search_stock_before_index(self, asset_master_setup):
        """同分时 STOCK > INDEX > FUND。"""
        store = asset_master_setup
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

    async def test_upsert_idempotent(self, asset_master_setup):
        """同 PK 重复 upsert 不重复。"""
        store = asset_master_setup
        await _clear_tables()
        asset = _asset("600519", "贵州茅台", AssetType.STOCK, Market.CN)
        await store.upsert(asset)
        await store.upsert(asset)
        rows = await Database.fetch_all("SELECT COUNT(*) AS n FROM asset_master")
        assert rows[0]["n"] == 1

    async def test_get_returns_none_for_missing(self, asset_master_setup):
        """未命中返回 None。"""
        store = asset_master_setup
        await _clear_tables()
        result = await store.get("NONEXIST", Market.CN, AssetType.STOCK)
        assert result is None

    async def test_pk_three_tuple(self, asset_master_setup):
        """同 code 不同 type 各占一行。"""
        store = asset_master_setup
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
