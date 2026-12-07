"""Tests for local DB reads, signal sorting, incremental sync, and TTL sync gate."""

from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from fcli import cli, db
from fcli.models import Asset, AssetType, ETFPremiumHistory, Market, Quote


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


async def test_auto_rates_incremental_and_failure_modes(tmp_path: Path, monkeypatch):
    # 1) Non-empty DB: stops after page 1 when min(page_dates) <= max_date
    pages_called: list[str] = []

    async def _fetch_one_page(url, params=None, **k):
        pages_called.append(params["pageNumber"])
        if params["pageNumber"] == "1":
            return {
                "result": {
                    "data": [
                        {"SOLAR_DATE": "2026-12-04 00:00:00", "EMM00166466": 1.56},
                        {"SOLAR_DATE": "2026-12-03 00:00:00", "EMM00166466": 1.55},
                    ]
                }
            }
        return {"result": {"data": []}}

    monkeypatch.setattr(cli.http_client, "fetch", _fetch_one_page)
    async with db.session(tmp_path / "rates_inc.db"):
        await db.execute("INSERT INTO treasury_yield_history (trade_date, y10) VALUES ('2026-12-03', 1.55)")
        n = await cli._auto_rates()
    assert n == 2
    assert pages_called == ["1"]

    # 2) Gap spans pages: keeps paging until min(page_dates) <= max_date
    pages_called.clear()

    async def _fetch_two_pages(url, params=None, **k):
        pages_called.append(params["pageNumber"])
        if params["pageNumber"] == "1":
            return {"result": {"data": [{"SOLAR_DATE": "2026-12-04", "EMM00166466": 1.56}]}}
        if params["pageNumber"] == "2":
            return {"result": {"data": [{"SOLAR_DATE": "2026-12-02", "EMM00166466": 1.54}]}}
        return {"result": {"data": []}}

    monkeypatch.setattr(cli.http_client, "fetch", _fetch_two_pages)
    async with db.session(tmp_path / "rates_gap.db"):
        await db.execute("INSERT INTO treasury_yield_history (trade_date, y10) VALUES ('2026-12-02', 1.54)")
        n = await cli._auto_rates()
    assert n == 2
    assert pages_called == ["1", "2"]

    # 3) Empty DB: pages until empty batch
    pages_called.clear()
    async with db.session(tmp_path / "rates_empty.db"):
        n = await cli._auto_rates()
    assert n == 2
    assert pages_called == ["1", "2", "3"]

    # 4) Review Focus #2: mid-pagination None raises RuntimeError (no partial commit)
    async def _fetch_mid_fail(url, params=None, **k):
        if params["pageNumber"] == "1":
            return {"result": {"data": [{"SOLAR_DATE": "2026-12-04", "EMM00166466": 1.56}]}}
        return None

    monkeypatch.setattr(cli.http_client, "fetch", _fetch_mid_fail)
    async with db.session(tmp_path / "rates_fail.db"):
        with pytest.raises(RuntimeError):
            await cli._auto_rates()
        row = await db.fetch_one("SELECT COUNT(*) AS n FROM treasury_yield_history")
    assert row["n"] == 0


async def test_auto_valuations_raises_on_empty(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cli.http_client, "fetch", AsyncMock(return_value=None))
    async with db.session(tmp_path / "val_err.db"):
        with pytest.raises(RuntimeError, match="蛋卷接口无响应"):
            await cli._auto_valuations()


async def test_auto_refresh_reports_partial_etf_save_and_backfill_failures(monkeypatch):
    # Review Focus #3: partial ETF missing, save failure, and backfill -1 all surface in failures
    assets = [
        Asset(code="159612", api_code="159612", name="标普", market=Market.CN, type=AssetType.FUND),
        Asset(code="159659", api_code="159659", name="纳指", market=Market.CN, type=AssetType.FUND),
        Asset(code="003376", api_code="003376", name="债基", market=Market.CN, type=AssetType.FUND),
    ]
    rec = ETFPremiumHistory(
        etf_code="159612", etf_name="标普", trade_date=date(2026, 12, 2), close_price=2.0, nav=1.9, premium_rate=5.0
    )
    prem = MagicMock()
    prem.update_history = AsyncMock(return_value=[rec])
    prem.last_save_succeeded = False
    hist = MagicMock()
    hist.backfill = AsyncMock(return_value={"159612": 10, "159659": 10, "003376": -1})
    monkeypatch.setattr(cli, "premium_service", prem)
    monkeypatch.setattr(cli, "history_service", hist)

    failures = await cli._auto_refresh(assets)
    joined = " ".join(failures)
    assert "159659" in joined
    assert "入库不完整" in joined
    assert "003376" in joined


async def test_sync_gate_matrix_and_isolation(tmp_path: Path, monkeypatch):
    base_now = datetime(2026, 12, 4, 1, 12, 0)  # UTC -> 09:12 CN
    clock = {"now": base_now}
    monkeypatch.setattr(cli, "utcnow", lambda: clock["now"])
    monkeypatch.setattr(cli.config, "sync_ttl", 43200)

    calls: list[str] = []

    async def _ok_refresh(assets, *, full=False):
        calls.append("history:full" if full else "history")
        return []

    async def _ok_rates():
        calls.append("treasury")
        return 1000

    async def _ok_val():
        calls.append("valuation")
        return 63

    monkeypatch.setattr(cli, "_auto_refresh", _ok_refresh)
    monkeypatch.setattr(cli, "_auto_rates", _ok_rates)
    monkeypatch.setattr(cli, "_auto_valuations", _ok_val)

    a1 = Asset(code="159612", api_code="159612", name="标普", market=Market.CN, type=AssetType.FUND)
    a2 = Asset(code="003376", api_code="003376", name="债基", market=Market.CN, type=AssetType.FUND)
    a3 = Asset(code="000218", api_code="000218", name="黄金", market=Market.CN, type=AssetType.FUND)

    async with db.session(tmp_path / "gate.db"):
        # 1) Cold DB -> runs all 3 in order: history -> treasury -> valuation
        r1 = await cli._sync_if_stale([a1, a2])
        assert calls == ["history", "treasury", "valuation"]
        assert r1.failed == []
        assert cli._format_sync_summary(r1) == "已同步：国债 1000 条、估值 63 条、溢价+净值历史"

        # 2) Within TTL -> 0 sync calls; summary shows CN time
        calls.clear()
        clock["now"] = base_now + timedelta(hours=2)
        r2 = await cli._sync_if_stale([a1, a2])
        assert calls == []
        assert (
            cli._format_sync_summary(r2) == "读本地库 · 上次同步 12-04 09:12（12 小时内不重拉；fin --refresh 强制更新）"
        )

        # 3) Review Focus #4: watchlist shrinks -> still 0 sync calls
        r_shrink = await cli._sync_if_stale([a1])
        assert calls == [] and r_shrink.synced == []

        # 4) Watchlist grows -> only history runs; earliest_synced_at still reflects oldest of the 3 keys (09:12 CN)
        r_grow = await cli._sync_if_stale([a1, a2, a3])
        assert calls == ["history"]
        assert r_grow.synced == ["溢价+净值历史"]
        calls.clear()
        r_after_grow = await cli._sync_if_stale([a1, a2, a3])
        assert calls == []
        assert "12-04 09:12" in cli._format_sync_summary(r_after_grow)

        # 5) Force refresh -> runs all 3 even within TTL
        calls.clear()
        r_force = await cli._sync_if_stale([a1, a2, a3], force=True)
        assert calls == ["history:full", "treasury", "valuation"]
        assert r_force.failed == [] and len(r_force.synced) == 3

        # 6) Expired -> runs all 3; valuation fails -> other 2 stamped, valuation unstamped and retried
        calls.clear()
        clock["now"] = base_now + timedelta(hours=15)

        async def _fail_val():
            calls.append("valuation")
            raise RuntimeError("蛋卷接口无响应")

        monkeypatch.setattr(cli, "_auto_valuations", _fail_val)
        r_part = await cli._sync_if_stale([a1, a2, a3])
        assert calls == ["history", "treasury", "valuation"]
        assert (
            "已同步：国债 1000 条、溢价+净值历史；失败：估值（蛋卷接口无响应）→ 沿用本地数据，下次重试"
            == cli._format_sync_summary(r_part)
        )

        # Next run within TTL retries ONLY valuation
        calls.clear()
        monkeypatch.setattr(cli, "_auto_valuations", _ok_val)
        r_retry = await cli._sync_if_stale([a1, a2, a3])
        assert calls == ["valuation"]
        assert r_retry.synced == ["估值 63 条"]

        # 7) Review Focus #4: corrupt synced_at falls back to stale without crashing
        calls.clear()
        await db.execute("UPDATE sync_state SET synced_at = 'bad-ts' WHERE key = 'treasury'")
        await cli._sync_if_stale([a1, a2, a3])
        assert calls == ["treasury"]
