"""Tests for local DB reads, signal sorting, incremental sync, and TTL sync gate."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from fcli import cli, db
from fcli.models import Asset, AssetType, Market, Quote


async def test_cn10y_percentile_reads_local_db_and_handles_stale_rows(tmp_path: Path, monkeypatch):
    # Ensure no HTTP call is made
    async def _no_http(*a, **k):
        raise AssertionError("HTTP should not be called")

    monkeypatch.setattr(cli.http_client, "fetch", _no_http)
    today = date.today()
    latest_d = today - timedelta(days=10)
    recent = [
        ((today - timedelta(days=90)).isoformat(), 1.50),
        ((today - timedelta(days=60)).isoformat(), 1.60),
        (latest_d.isoformat(), 1.70),
        ((today - timedelta(days=600)).isoformat(), 2.50),
    ]
    async with db.session(tmp_path / "cn10.db"):
        assert await cli._cn10y_percentile() is None
        await db.execute_many(
            "INSERT INTO treasury_yield_history (trade_date, y10) VALUES (?, ?)",
            recent,
        )
        res = await cli._cn10y_percentile()
    assert res is not None
    assert res["yield"] == pytest.approx(1.70)
    assert res["date"] == latest_d
    assert res["pct_1y"] == pytest.approx(100.0)
    assert res["pct_3y"] == pytest.approx(75.0)

    # Review Focus #1: DB only has >1y old rows -> pct_1y is None, _signal_rule_bond must not crash
    async with db.session(tmp_path / "cn10_old.db"):
        await db.execute(
            "INSERT INTO treasury_yield_history (trade_date, y10) VALUES (?, ?)",
            (today - timedelta(days=600)).isoformat(),
            2.10,
        )
        old_res = await cli._cn10y_percentile()
    assert old_res is not None and old_res["pct_1y"] is None
    assert cli._signal_rule_bond(old_res) == ("按计划定投", "10Y 数据不足")


async def test_equity_valuations_reads_only_latest_date_from_db(tmp_path: Path, monkeypatch):
    async def _no_http(*a, **k):
        raise AssertionError("HTTP should not be called")

    monkeypatch.setattr(cli.http_client, "fetch", _no_http)
    async with db.session(tmp_path / "val.db"):
        assert await cli._equity_valuations() == {}
        await db.execute_many(
            "INSERT INTO index_valuation_history (index_code, trade_date, pe_percentile) VALUES (?, ?, ?)",
            [
                ("CSI930740", "2026-12-03", 50.0),
                ("CSIH30269", "2026-12-03", 40.0),
                ("CSI930740", "2026-12-04", 95.0),
            ],
        )
        vals = await cli._equity_valuations()
    assert vals == {"CSI930740": {"pe_pct": 95.0}}


def test_build_signal_rows_sorts_desc_none_last_stable():
    assets = [
        Asset(code="A", api_code="A", name="债A", market=Market.CN, type=AssetType.FUND),
        Asset(code="B", api_code="B", name="债B", market=Market.CN, type=AssetType.FUND),
        Asset(code="C", api_code="C", name="债C", market=Market.CN, type=AssetType.FUND),
        Asset(code="D", api_code="D", name="债D", market=Market.CN, type=AssetType.FUND),
        Asset(code="E", api_code="E", name="债E", market=Market.CN, type=AssetType.FUND),
        Asset(code="F", api_code="F", name="债F", market=Market.CN, type=AssetType.FUND),
    ]
    now = datetime(2026, 12, 4, 10, 0)
    quotes = [
        Quote(
            code="A", name="债A", price=1.0, change_percent=-2.5, update_time=now, market=Market.CN, type=AssetType.FUND
        ),
        Quote(
            code="C", name="债C", price=1.0, change_percent=0.5, update_time=now, market=Market.CN, type=AssetType.FUND
        ),
        Quote(
            code="D", name="债D", price=1.0, change_percent=0.5, update_time=now, market=Market.CN, type=AssetType.FUND
        ),
        Quote(
            code="F", name="债F", price=1.0, change_percent=1.2, update_time=now, market=Market.CN, type=AssetType.FUND
        ),
    ]
    rows = cli._build_signal_rows(assets, quotes, {}, {}, {}, {}, None)
    assert [r["code"] for r in rows] == ["F", "C", "D", "A", "B", "E"]
    assert [r["change_pct"] for r in rows] == [1.2, 0.5, 0.5, -2.5, None, None]
