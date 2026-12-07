"""AssetPriceHistoryStore — SQLite 真库往返测试（:memory:）。"""

from datetime import date

import pytest

from fcli import db
from fcli.history import AssetPriceHistoryStore
from fcli.models import AssetPricePoint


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
    assert rows[0].trade_date == date(2026, 10, 30)
    assert rows[0].price == pytest.approx(4.01)
    assert rows[0].data_kind == "close"


async def test_upsert_same_pk_overwrites():
    store = AssetPriceHistoryStore()
    await store.upsert_batch([_p(price=4.01)])
    await store.upsert_batch([_p(price=4.05)])
    rows = await store.get_history("510300")
    assert len(rows) == 1
    assert rows[0].price == pytest.approx(4.05)


async def test_get_summary_counts_and_range():
    store = AssetPriceHistoryStore()
    await store.upsert_batch([_p(d=date(2026, 10, 1)), _p(d=date(2026, 10, 2)), _p(code="159915", d=date(2026, 10, 5))])
    summary = await store.get_summary(["510300", "159915"])
    by_code = {s["code"]: s for s in summary}
    assert by_code["510300"]["n"] == 2
    assert by_code["510300"]["first_date"] == "2026-10-01"
    assert by_code["510300"]["last_date"] == "2026-10-02"
    assert by_code["159915"]["n"] == 1


async def test_latest_authoritative_dates_ignores_quote_rows():
    """按来源取最新权威行（K 线/净值）；行情快照行不算，只有快照或没数据的代码不在返回里。"""
    store = AssetPriceHistoryStore()
    # 同一代码同一来源有更早的行：要的是最新一条，不是最早一条
    await store.upsert_batch([_p(d=date(2026, 11, 30)), _p(d=date(2026, 12, 3))])
    await store.insert_ignore_batch([_p(d=date(2026, 12, 7), source="quote")])
    await store.upsert_batch([_p(code="000218", d=date(2026, 12, 4), kind="nav", source="pingzhongdata")])
    await store.insert_ignore_batch([_p(code="003376", d=date(2026, 12, 7), kind="nav", source="quote")])
    await store.upsert_batch([_p(code="159915", d=date(2026, 12, 1))])
    await store.upsert_batch([_p(code="159915", d=date(2026, 12, 3), kind="nav", source="pingzhongdata")])

    latest = await store.latest_authoritative_dates(["510300", "000218", "003376", "159915", "999999"])

    assert latest == {
        "510300": {"kline": date(2026, 12, 3)},
        "000218": {"pingzhongdata": date(2026, 12, 4)},
        "159915": {"kline": date(2026, 12, 1), "pingzhongdata": date(2026, 12, 3)},
    }
    assert await store.latest_authoritative_dates([]) == {}
