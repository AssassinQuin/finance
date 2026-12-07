# fin 低频数据本地缓存 + 涨跌降序 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate redundant historical/macro HTTP fetches on `fin` (and `fcli signal`) by gating sync behind SQLite TTL timestamps, reading 10Y treasury yields and equity valuations from local SQLite, and sorting signal tables by today's change % descending.

**Architecture:** Persist per-category sync timestamps (`history`, `treasury`, `valuation`) in a new SQLite `sync_state` table (same DB as data, avoiding `cache.json` cross-instance clobbering). Gate `_query` and `_signal` through `_sync_if_stale` inside `db.session()`, switch `_cn10y_percentile` and `_equity_valuations` to local DB reads, make `_auto_rates` stop paging once it reaches `MAX(trade_date)`, and sort `_build_signal_rows` by numeric `change_pct` descending with missing quotes last.

**Tech Stack:** Python 3.11, asyncio, aiosqlite, Typer, Pydantic Settings, pytest (asyncio_mode=auto), ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-04-fin-local-cache-design.md`

## Global Constraints

- SQLite `sync_state` schema: `(key TEXT PRIMARY KEY, synced_at TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '')`; `synced_at` stored as naive UTC ISO via `fcli.times.utcnow()`.
- Default TTL: `Settings.sync_ttl: int = 43200` (12h), overridable via `FCLI_SYNC_TTL`.
- Three independent sync keys: `history`, `treasury`, `valuation`; run order when syncing: `history` (premium → backfill) → `treasury` → `valuation`.
- Stamp a key's timestamp ONLY when the entire category succeeds; surface failures explicitly in the summary line (R12).
- Do NOT touch `FileCache`, quote source priority, `kline.py`, `fund_nav.py`, `fcli rates`, or `fcli premium`.
- Zero new third-party dependencies.
- All new/modified functions in `src/fcli/` must have full type annotations (0 new `mypy` errors) and pass `ruff check` + `ruff format`.

## Review Focus

1. **Stale treasury DB (>1 year old) yields `pct_1y = None`**: `_signal_rule_bond(cn10)` currently compares `p < 25` unconditionally and would raise `TypeError`; must return `("按计划定投", "10Y 数据不足")` (pinned in Task 1).
2. **Mid-pagination network outage in `_auto_rates`**: if page 1 returns rows and page 2 returns `None` (HTTP failure), treating `None` as end-of-pages would truncate history and stamp `treasury`; must raise `RuntimeError` (pinned in Task 2).
3. **Partial ETF premium failure or incomplete DB save**: `gather_premium_history` swallows single-ETF errors and `save_history` can return `False`; `_auto_refresh` must report missing ETF codes or `last_save_succeeded is False` so `history` is not stamped (pinned in Task 2).
4. **Watchlist shrink vs grow and corrupt `synced_at`**: removing an asset from watchlist must NOT trigger `history` resync (current codes ⊆ saved `scope`); adding a new code MUST trigger resync within TTL; unparseable `synced_at` must fall back to stale instead of crashing (pinned in Task 2).
5. **Summary timezone conversion & tie/missing-quote sort stability**: naive UTC `earliest_synced_at` must render in `Asia/Shanghai` (`MM-DD HH:MM`) taking the earliest of the 3 keys; `_build_signal_rows` must place missing quotes (`None`) after negative quotes and preserve watchlist order across equal `change_percent` and multiple `None`s (pinned in Task 1 & Task 2).

---

### Task 1: Schema, `sync_ttl` config, local DB read paths & change-% sorting

**Files:**
- Modify: `src/fcli/db.py:16-52`
- Modify: `src/fcli/config.py:42-50`
- Modify: `src/fcli/cli.py:48-70,410-433,475-639`
- Create: `tests/unit/test_sync_gate.py`

**Interfaces:**
- Consumes: existing `db.fetch_all`, `db.session`, `fcli.times.years_ago`, `fcli.premium.percentile_rank`.
- Produces:
  - `sync_state` table in `db._SCHEMA`
  - `Settings.sync_ttl: int = 43200`
  - `async def _cn10y_percentile() -> dict | None` (reads `treasury_yield_history`; requires open `db.session()`)
  - `async def _equity_valuations() -> dict[str, dict]` (reads `index_valuation_history` at `MAX(trade_date)`, mapping `index_code -> {"pe_pct": float}`; requires open `db.session()`)
  - `def _signal_rule_bond(cn10: dict | None) -> tuple[str, str]` (handles `cn10 is None or cn10.get("pct_1y") is None`)
  - `def _build_signal_rows(...) -> list[dict]` (adds numeric `"change_pct": float | None`, sorted descending by `change_pct`, `None` last, stable on ties)

- [ ] **Step 1: Write failing tests in `tests/unit/test_sync_gate.py`**

```python
"""Tests for local DB reads, signal sorting, incremental sync, and TTL sync gate."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from fcli import cli, db
from fcli.config import Settings
from fcli.models import Asset, AssetType, Market, Quote


async def test_sync_state_table_and_config_default(tmp_path: Path):
    assert Settings().sync_ttl == 43200
    async with db.session(tmp_path / "schema.db"):
        await db.execute(
            "INSERT OR REPLACE INTO sync_state (key, synced_at, scope) VALUES (?, ?, ?)",
            "history",
            "2026-12-04T01:12:00",
            "000218,159612",
        )
        row = await db.fetch_one("SELECT key, synced_at, scope FROM sync_state WHERE key = ?", "history")
    assert row == {"key": "history", "synced_at": "2026-12-04T01:12:00", "scope": "000218,159612"}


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
        Quote(code="A", name="债A", price=1.0, change_percent=-2.5, update_time=now, market=Market.CN, type=AssetType.FUND),
        Quote(code="C", name="债C", price=1.0, change_percent=0.5, update_time=now, market=Market.CN, type=AssetType.FUND),
        Quote(code="D", name="债D", price=1.0, change_percent=0.5, update_time=now, market=Market.CN, type=AssetType.FUND),
        Quote(code="F", name="债F", price=1.0, change_percent=1.2, update_time=now, market=Market.CN, type=AssetType.FUND),
    ]
    rows = cli._build_signal_rows(assets, quotes, {}, {}, {}, {}, None)
    assert [r["code"] for r in rows] == ["F", "C", "D", "A", "B", "E"]
    assert [r["change_pct"] for r in rows] == [1.2, 0.5, 0.5, -2.5, None, None]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_sync_gate.py -v`
Expected: FAIL (`AttributeError: 'Settings' object has no attribute 'sync_ttl'` / `_equity_valuations` missing / HTTP called / unsorted rows).

- [ ] **Step 3: Implement schema, config, DB read paths, bond guard, and sorting**

1. `src/fcli/db.py`: append `sync_state` DDL to `_SCHEMA` verbatim from Global Constraints.
2. `src/fcli/config.py`: add `sync_ttl: int = Field(default=43200)` under the cache TTL section.
3. `src/fcli/cli.py`:
   - Replace `_fetch_equity_valuations` with `async def _equity_valuations() -> dict[str, dict]`: query `SELECT index_code, pe_percentile FROM index_valuation_history WHERE trade_date = (SELECT MAX(trade_date) FROM index_valuation_history)` and return `{r["index_code"]: {"pe_pct": float(r["pe_percentile"]) if r["pe_percentile"] is not None else 0.0} for r in rows if r["index_code"]}`.
   - Rewrite `async def _cn10y_percentile() -> dict | None`: query `SELECT trade_date, y10 FROM treasury_yield_history WHERE y10 IS NOT NULL ORDER BY trade_date`, compute `one_year = years_ago(today, 1)` and `three_year = years_ago(today, 3)`, return `{"yield": latest_y, "date": latest_d, "pct_1y": ..., "pct_3y": ...}` (or `None` if empty).
   - Guard `_signal_rule_bond(cn10)`: `if not cn10 or cn10.get("pct_1y") is None: return ("按计划定投", "10Y 数据不足")`.
   - Move `cn10 = await _cn10y_percentile()` and `valuations = await _equity_valuations()` inside `async with db.session():` in both `_query()` and `_signal()`.
   - In `_build_signal_rows`: include `"change_pct": quote.change_percent if quote else None` in each row dict, then sort with `rows.sort(key=lambda r: (r["change_pct"] is not None, r["change_pct"] if r["change_pct"] is not None else float("-inf")), reverse=True)`.

- [ ] **Step 4: Run tests and linters to verify Task 1**

Run: `python -m pytest tests/unit/test_sync_gate.py -v && python -m pytest tests/ -q`
Expected: All tests in `test_sync_gate.py` PASS; full test suite PASSES.

Run: `ruff check src/fcli/db.py src/fcli/config.py src/fcli/cli.py tests/unit/test_sync_gate.py && mypy src/fcli/db.py src/fcli/config.py`
Expected: `db.py`, `config.py`, `test_sync_gate.py` clean; no new errors in `cli.py`.

- [ ] **Step 5: Commit Task 1**

```bash
git add src/fcli/db.py src/fcli/config.py src/fcli/cli.py tests/unit/test_sync_gate.py
git commit -m "feat(v6): add sync_state schema, local DB readers for 10Y/valuations, and change-% desc sort"
```

---

### Task 2: Incremental treasury fetch, TTL sync gate, `--refresh` wiring, tests & docs

**Files:**
- Modify: `src/fcli/cli.py:1-225,530-555`
- Modify: `tests/unit/test_sync_gate.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/unit/test_watchlist_cmd.py:37-57`
- Modify: `tests/unit/test_query_premium_ordering.py`
- Modify: `AGENTS.md:9-22,62-66`
- Modify: `README.md:11-26,35-43`

**Interfaces:**
- Consumes: Task 1's `sync_state`, `config.sync_ttl`, `_cn10y_percentile`, `_equity_valuations`, `_build_signal_rows`.
- Produces:
  - `async def _auto_rates() -> int` (incremental pagination using `MAX(trade_date)`, raises `RuntimeError` on HTTP failure / empty page 1)
  - `async def _auto_valuations() -> int` (raises `RuntimeError("蛋卷接口无响应")` on invalid/empty response)
  - `async def _auto_refresh(assets: list[Asset]) -> list[str]` (returns list of failure reason strings; empty list on full success)
  - `@dataclass class _SyncReport`: `synced: list[str]`, `failed: list[tuple[str, str]]`, `earliest_synced_at: datetime | None`
  - `async def _sync_if_stale(assets: list[Asset], *, force: bool = False) -> _SyncReport`
  - `def _format_sync_summary(report: _SyncReport) -> str`
  - `_default(ctx: typer.Context, refresh: Annotated[bool, typer.Option("--refresh", help="强制刷新国债、估值、ETF 溢价与历史净值")] = False) -> None`
  - `async def _query(*, force: bool = False) -> None`
  - `async def _signal() -> None` (runs `_sync_if_stale(assets, force=False)` inside `db.session()` and prints summary)

- [ ] **Step 1: Write failing tests in `tests/unit/test_sync_gate.py` and `tests/test_cli.py`**

Append to `tests/unit/test_sync_gate.py`:

```python
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

from fcli.models import ETFPremiumHistory


async def test_auto_rates_incremental_and_failure_modes(tmp_path: Path, monkeypatch):
    # 1) Non-empty DB: stops after page 1 when min(page_dates) <= max_date
    pages_called: list[str] = []

    async def _fetch_one_page(url, params=None, **k):
        pages_called.append(params["pageNumber"])
        if params["pageNumber"] == "1":
            return {"result": {"data": [{"SOLAR_DATE": "2026-12-04 00:00:00", "EMM00166466": 1.56},
                                        {"SOLAR_DATE": "2026-12-03 00:00:00", "EMM00166466": 1.55}]}}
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

    async def _ok_refresh(assets):
        calls.append("history")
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
        assert cli._format_sync_summary(r2) == "读本地库 · 上次同步 12-04 09:12（12 小时内不重拉；fin --refresh 强制更新）"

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
        assert calls == ["history", "treasury", "valuation"]

        # 6) Expired -> runs all 3; valuation fails -> other 2 stamped, valuation unstamped and retried
        calls.clear()
        clock["now"] = base_now + timedelta(hours=15)

        async def _fail_val():
            calls.append("valuation")
            raise RuntimeError("蛋卷接口无响应")

        monkeypatch.setattr(cli, "_auto_valuations", _fail_val)
        r_part = await cli._sync_if_stale([a1, a2, a3])
        assert calls == ["history", "treasury", "valuation"]
        assert "已同步：国债 1000 条、溢价+净值历史；失败：估值（蛋卷接口无响应）→ 沿用本地数据，下次重试" == cli._format_sync_summary(r_part)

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
```

In `tests/test_cli.py`, add:

```python
def test_help_mentions_refresh():
    r = runner.invoke(app, ["-h"])
    assert r.exit_code == 0
    assert "--refresh" in r.output
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/unit/test_sync_gate.py tests/test_cli.py -v`
Expected: FAIL (`_sync_if_stale` / `_format_sync_summary` missing, `--refresh` not in `-h`, `_auto_rates` not incremental, `_auto_valuations` doesn't raise).

- [ ] **Step 3: Implement incremental sync, gate, summary formatter, and CLI wiring in `src/fcli/cli.py`**

1. Imports in `src/fcli/cli.py`: add `from dataclasses import dataclass`, `from datetime import date, datetime, timedelta, timezone`, `from zoneinfo import ZoneInfo`, `from fcli.config import config`, `from fcli.times import utcnow, years_ago`. Define `_CN_TZ = ZoneInfo("Asia/Shanghai")`.
2. `async def _auto_rates() -> int`:
   - Query `SELECT MAX(trade_date) AS max_date FROM treasury_yield_history` (`max_existing: str | None`).
   - Page `for page in range(1, 10):`: fetch `_RATES_URL` with `dict(_RATES_PARAMS, pageNumber=str(page))`. If `not isinstance(data, dict)`: raise `RuntimeError("国债接口无响应")`. Extract `batch = (data.get("result") or {}).get("data") or []`. If `not batch`: `break`. Parse dates in `batch` to ISO; append rows; if `max_existing` and `page_dates` and `min(page_dates) <= max_existing`: `break`.
   - Build `values`; if `not values`: raise `RuntimeError("国债接口无数据")`. Upsert with `INSERT OR REPLACE INTO treasury_yield_history ...` and return row count.
3. `async def _auto_valuations() -> int`:
   - Fetch Danjuan URL; if `not isinstance(data, dict)`: raise `RuntimeError("蛋卷接口无响应")`. Extract `items = (data.get("data") or {}).get("items") or []`; if `not items`: raise `RuntimeError("蛋卷接口无响应")`. Upsert and return row count (do not swallow exceptions).
4. `async def _auto_refresh(assets: list[Asset]) -> list[str]`:
   - Return `failures: list[str]`.
   - For ETF premium (`etf_codes`): catch exceptions into `failures.append(f"溢价({e})")`; otherwise check `missing = [c for c in etf_codes if c not in {r.etf_code for r in records}]` (`failures.append(f"溢价缺失({','.join(missing)})")`) and `if records and not premium_service.last_save_succeeded: failures.append("溢价入库不完整")`.
   - For `history_service.backfill(assets, since=five_years_ago)`: catch exceptions into `failures.append(f"回填({e})")`; otherwise collect `[c for c, n in bf_res.items() if n == -1]` (`failures.append(f"回填失败({','.join(failed_codes)})")`).
5. `_SyncReport`, `_sync_if_stale(assets: list[Asset], *, force: bool = False) -> _SyncReport`, `_format_sync_summary(report: _SyncReport) -> str`:
   - Read all rows from `sync_state`; parse `synced_at` via `datetime.fromisoformat` (log warning & treat as missing on `ValueError`).
   - Stale check per key: `force or key not in state or (now - synced_at) >= timedelta(seconds=config.sync_ttl)`; for `"history"`, also stale if `not {a.code for a in assets}.issubset({c for c in scope.split(",") if c})`.
   - Run stale categories in order `history` → `treasury` → `valuation`. Only stamp `INSERT OR REPLACE INTO sync_state (key, synced_at, scope) VALUES (?, ?, ?)` when a category succeeds (`scope = ",".join(sorted(a.code for a in assets))` for `history`, `""` for others).
   - Build `report.synced` in display order: `treasury` (`f"国债 {n} 条"`), `valuation` (`f"估值 {n} 条"`), `history` (`"溢价+净值历史"`).
   - Compute `earliest_synced_at = min(ts for ts, _ in state.values()) if state else None` (using updated `state` timestamps).
   - `_format_sync_summary(report)`:
     - Format TTL (`>= 3600` & divisible → `f"{ttl // 3600} 小时"`, `>= 60` & divisible → `f"{ttl // 60} 分钟"`, else `f"{ttl} 秒"`).
     - No synced & no failed: `f"读本地库 · 上次同步 {ts_str}（{ttl_str}内不重拉；fin --refresh 强制更新）"` where `ts_str = report.earliest_synced_at.replace(tzinfo=timezone.utc).astimezone(_CN_TZ).strftime("%m-%d %H:%M")` (or `"未知"` if `None`).
     - Synced & no failed: `f"已同步：{'、'.join(report.synced)}"`.
     - Synced & failed: `f"已同步：{'、'.join(report.synced)}；失败：{'、'.join(f'{k}（{r}）' for k, r in report.failed)} → 沿用本地数据，下次重试"`.
     - No synced & failed: `f"失败：{'、'.join(f'{k}（{r}）' for k, r in report.failed)} → 沿用本地数据，下次重试"`.
6. Wire CLI:
   - `_default(ctx: typer.Context, refresh: Annotated[bool, typer.Option("--refresh", help="强制刷新国债、估值、ETF 溢价与历史净值")] = False) -> None`: call `run_command(_query(force=refresh), "获取行情失败")`.
   - `async def _query(*, force: bool = False) -> None`: inside `db.session()`, run `_record_history_snapshot(quotes)`, `report = await _sync_if_stale(assets, force=force)`, then `_latest_premiums`, `_percentile_rows`, `_trend`, `_cn10y_percentile`, `_equity_valuations`. Print compact table + `ConsolePresenter.print_info(_format_sync_summary(report))`.
   - `async def _signal() -> None`: inside `db.session()`, run `report = await _sync_if_stale(assets, force=False)` before reading DB; after printing table and legend infos, print `ConsolePresenter.print_info(_format_sync_summary(report))`.

- [ ] **Step 4: Update affected existing tests**

1. `tests/unit/test_watchlist_cmd.py`: in `TestQuery.test_query_with_assets`, patch `fcli.cli._sync_if_stale` with an `AsyncMock(return_value=cli._SyncReport(synced=[], failed=[], earliest_synced_at=datetime(2026, 12, 4, 1, 0)))` so `TestQuery` runs 100% offline.
2. `tests/unit/test_query_premium_ordering.py`: pass `tmp_path` to test, bind `cli.db.session` to a real temporary SQLite DB (`lambda: real_session(tmp_path / "order.db")`), stub `cli._auto_rates` and `cli._auto_valuations` to `AsyncMock(return_value=0)`, stub `cli.ConsolePresenter.print_compact_signal_table` and `print_info`, and call `await cli._query(force=True)`.

- [ ] **Step 5: Update documentation**

1. `AGENTS.md`:
   - In `## CLI（全部命令）`, add `fcli --refresh                    # 强制刷新国债/估值/ETF 溢价与历史净值` and mention `fcli signal` / `fcli rates`.
   - In `### 存储`, update the table list to all 5 tables (`etf_premium_history`、`asset_price_history`、`treasury_yield_history`、`index_valuation_history`、`sync_state`) and add one line explaining the `sync_state` TTL gate (`FCLI_SYNC_TTL`，默认 12h，整类成功才盖章，`fin --refresh` 强制更新).
2. `README.md`:
   - Add `fcli --refresh                    # 强制刷新低频数据（国债/估值/ETF 溢价与历史）` under `## 使用（全部命令）`.
   - Add `FCLI_SYNC_TTL=43200          # 低频数据同步缓存 TTL（秒，默认 12 小时）` under `## 配置（可选，.env）`.

- [ ] **Step 6: Run full test suite, ruff, and mypy verification**

Run:
```bash
python -m pytest tests/ -q
ruff check --fix src/fcli/cli.py src/fcli/db.py src/fcli/config.py tests/test_cli.py tests/unit/test_sync_gate.py tests/unit/test_watchlist_cmd.py tests/unit/test_query_premium_ordering.py
ruff format src/fcli/cli.py src/fcli/db.py src/fcli/config.py tests/test_cli.py tests/unit/test_sync_gate.py tests/unit/test_watchlist_cmd.py tests/unit/test_query_premium_ordering.py
mypy src/fcli/db.py src/fcli/config.py
```
Expected: All pytest cases PASS; `ruff check` 0 errors; `ruff format --check` clean; `mypy` 0 errors on `db.py`/`config.py` and no new errors on `cli.py`.

- [ ] **Step 7: Commit Task 2 (including spec & plan)**

```bash
git add src/fcli/cli.py tests/test_cli.py tests/unit/test_sync_gate.py tests/unit/test_watchlist_cmd.py tests/unit/test_query_premium_ordering.py AGENTS.md README.md docs/superpowers/specs/2026-12-04-fin-local-cache-design.md docs/superpowers/plans/2026-12-04-fin-local-cache.md
git commit -m "feat(v6): gate fin/signal sync via sqlite sync_state TTL and add --refresh"
```
