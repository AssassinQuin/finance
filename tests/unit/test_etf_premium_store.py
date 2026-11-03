"""ETFPremiumStore — SQLite 真库往返测试（:memory:）。"""

from datetime import date

import pytest

from fcli.core import db
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.core.stores.etf_premium import ETFPremiumStore


@pytest.fixture(autouse=True)
async def _db():
    await db.init(":memory:")
    yield
    await db.close()


def _rec(**over):
    base = {
        "etf_code": "513100",
        "etf_name": "纳指ETF",
        "trade_date": date(2026, 10, 30),
        "close_price": 2.239,
        "nav": 1.8983,
        "premium_rate": 17.95,
    }
    base.update(over)
    return ETFPremiumHistory(**base)  # type: ignore[arg-type]


async def test_save_and_latest_roundtrip():
    store = ETFPremiumStore()
    assert await store.save_history([_rec()]) is True
    latest = await store.get_latest(["513100"])
    assert len(latest) == 1
    assert latest[0].trade_date == date(2026, 10, 30)  # TEXT → date 往返
    assert latest[0].premium_rate == pytest.approx(17.95)
    assert latest[0].close_price == pytest.approx(2.239)


async def test_upsert_same_pk_overwrites():
    store = ETFPremiumStore()
    assert await store.save_history([_rec()]) is True
    assert await store.save_history([_rec(close_price=2.700)]) is True
    rows = await store.get_history(["513100"])
    assert len(rows) == 1
    assert rows[0].close_price == pytest.approx(2.700)


async def test_get_history_limit_and_order():
    store = ETFPremiumStore()
    recs = [_rec(trade_date=date(2026, 10, d), premium_rate=float(d)) for d in (1, 2, 3, 4, 5)]
    assert await store.save_history(recs) is True
    rows = await store.get_history(["513100"], limit=3)
    assert len(rows) == 3
    assert [r.trade_date for r in rows] == [date(2026, 10, 5), date(2026, 10, 4), date(2026, 10, 3)]


async def test_latest_picks_most_recent_per_code():
    store = ETFPremiumStore()
    recs = [
        _rec(etf_code="513100", trade_date=date(2026, 10, 29), premium_rate=16.0),
        _rec(etf_code="513100", trade_date=date(2026, 10, 30), premium_rate=17.95),
        _rec(etf_code="513500", trade_date=date(2026, 10, 28), premium_rate=9.0),
    ]
    assert await store.save_history(recs) is True
    latest = {r.etf_code: r for r in await store.get_latest(["513100", "513500"])}
    assert latest["513100"].trade_date == date(2026, 10, 30)
    assert latest["513500"].trade_date == date(2026, 10, 28)


async def test_get_last_update_returns_iso_string():
    store = ETFPremiumStore()
    assert await store.save_history([_rec()]) is True
    ts = await store.get_last_update("513100")
    assert ts is not None and str(ts).startswith("20")


async def test_save_failure_returns_false_not_raise():
    """:memory: 库删表后 save 应返回 False（R12 由调用方 warning），不抛异常。"""
    store = ETFPremiumStore()
    await db.execute("DROP TABLE etf_premium_history")
    assert await store.save_history([_rec()]) is False
