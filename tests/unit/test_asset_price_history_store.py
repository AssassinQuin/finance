"""AssetPriceHistoryStore — SQLite 真库往返测试（:memory:）。"""

from datetime import date

import pytest

from fcli.core import db
from fcli.core.models.asset_price import AssetPricePoint
from fcli.core.stores.asset_price_history import AssetPriceHistoryStore


@pytest.fixture(autouse=True)
async def _db():
    await db.init(":memory:")
    yield
    await db.close()


def _p(code="510300", d=date(2026, 10, 30), price=4.01, kind="close", source="kline"):
    return AssetPricePoint(code=code, trade_date=d, price=price, data_kind=kind, source=source)


async def test_upsert_and_get_roundtrip():
    store = AssetPriceHistoryStore()
    n = await store.upsert_batch([_p()])
    assert n == 1
    rows = await store.get_history("510300")
    assert len(rows) == 1
    assert rows[0].trade_date == date(2026, 10, 30)  # TEXT → date 往返
    assert rows[0].price == pytest.approx(4.01)
    assert rows[0].data_kind == "close"


async def test_upsert_same_pk_overwrites():
    store = AssetPriceHistoryStore()
    await store.upsert_batch([_p(price=4.01)])
    await store.upsert_batch([_p(price=4.05)])
    rows = await store.get_history("510300")
    assert len(rows) == 1
    assert rows[0].price == pytest.approx(4.05)


async def test_get_history_since_filter():
    store = AssetPriceHistoryStore()
    await store.upsert_batch(
        [
            _p(d=date(2026, 10, 1)),
            _p(d=date(2026, 10, 2)),
            _p(d=date(2026, 10, 3)),
        ]
    )
    rows = await store.get_history("510300", since=date(2026, 10, 2))
    assert [r.trade_date for r in rows] == [date(2026, 10, 2), date(2026, 10, 3)]


async def test_get_summary_counts_and_range():
    store = AssetPriceHistoryStore()
    await store.upsert_batch(
        [
            _p(d=date(2026, 10, 1)),
            _p(d=date(2026, 10, 2)),
            _p(code="159915", d=date(2026, 10, 5)),
        ]
    )
    summary = await store.get_summary(["510300", "159915"])
    by_code = {s["code"]: s for s in summary}
    assert by_code["510300"]["n"] == 2
    assert by_code["510300"]["first_date"] == "2026-10-01"
    assert by_code["510300"]["last_date"] == "2026-10-02"
    assert by_code["159915"]["n"] == 1


async def test_upsert_empty_returns_zero():
    store = AssetPriceHistoryStore()
    assert await store.upsert_batch([]) == 0
