# fin 历史同步按代码增量 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `fin` 到期同步时，溢价历史和价格/净值历史每只代码只补本地库之后的数据（起点 = 该代码最新一条权威数据的日期，含当日）；`fin --refresh` 全量重拉 5 年。

**Architecture:** 起点由各域服务自己解析（每张表知道自己的数据到哪了），`cli._auto_refresh` 只多传一个开关。`AssetPriceHistoryStore` 加一个按代码取最新权威日期的查询；`ETFPremiumService` 复用已有的 `get_latest`。

**Tech Stack:** Python 3.11 + asyncio + aiosqlite + pytest（asyncio auto）

**Spec:** `docs/superpowers/specs/2026-12-07-fin-incremental-history-sync-design.md`

## Global Constraints

- 在 worktree `.claude/worktrees/fin-local-cache`（分支 `worktree-fin-local-cache`）里做；不动主检出；**不合并进 main、不 push**（合并前要问用户）。
- 默认行为不变：`fcli premium`（`cli.py:886`）和 `watchlist add`（`cli.py:460`）的调用不动，`incremental` 缺省为 `False`。
- 测试只加 3 条、改写 1 条、扩 1 条既有用例，不再加（用户方针：不堆用例）。基线 119 passed。
- ruff / mypy 以"不新增"为准（基线本身不干净）：ruff 6 条（`premium.py` F401；`render.py` I001 + F841×4）；`ruff format --check` 只报 `src/fcli/premium.py`；mypy 56 条（cache 7、cli 15、http 4、logger 14、quotes 1、render 9、sources/etf88 2、watchlist 4）。**不对 `premium.py` 跑整文件 `ruff format`**（会顺带改无关代码）。
- DB 访问包在 `db.session()` 里；失败显性化（R12）：`backfill` 单只失败仍返回 -1，`_auto_refresh` 仍把失败汇总成说明。
- conventional commits；禁止 `--no-verify`；只提交任务点名的文件。

## Review Focus

1. 周末、节假日后的第一次到期同步，窗口里没有新 K 线：不应报"溢价缺失"。靠起点含当日——`fetch_history(start_date=最新日)` 至少重取那一行；既有 `test_etf_premium_scraper_aligns_price_and_nav_by_trade_date` 钉住起点当天有记录，真实源由 Task 3 的实跑验证。
2. 当天盘中的 K 线临时价成了最新权威行：下次同步要用收盘价覆盖——Task 1 的 backfill 用例断言 K 线起点等于最新权威日。
3. 代码只有行情快照行（新加代码当天跑过 `fin`）：必须全量回填——Task 1 的 store 用例和 backfill 用例（003376）。
4. 本地库中间缺行：增量不补，`fin --refresh` 全量补——Task 3 的 `_auto_refresh` 用例（`full=True` → `incremental=False`）和实跑的第二遍。
5. 新加代码触发到期同步：其余代码不应被全量重拉——Task 1 的 backfill 用例在同一次调用里 007605/159612 增量、003376 全量。

---

### Task 1: 价格/净值历史按代码增量

**Files:**
- Modify: `src/fcli/history.py`（`AssetHistoryService.backfill` 68-88；`AssetPriceHistoryStore` 在 `get_summary` 之后加方法）
- Test: `tests/unit/test_asset_price_history_store.py`（加 1 条）、`tests/unit/test_asset_history_service.py`（`TestBackfill` 加 1 条）

**Interfaces:**
- Produces: `AssetPriceHistoryStore.latest_authoritative_dates(codes: list[str]) -> dict[str, date]`——每只代码 `MAX(trade_date)`，只算 `source != 'quote'` 的行；没有权威数据的代码不在返回里，`codes` 为空返回 `{}`。
- Produces: `AssetHistoryService.backfill(assets: list[Asset], since: date | None = None, *, incremental: bool = False) -> dict[str, int]`——`incremental=True` 时每只的起点取上面的字典，取不到用 `since`。

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_asset_price_history_store.py` 末尾追加：

```python
async def test_latest_authoritative_dates_ignores_quote_rows():
    """增量起点只认权威行（K 线/净值）；只有行情快照的代码、没数据的代码都不在返回里。"""
    store = AssetPriceHistoryStore()
    await store.upsert_batch([_p(d=date(2026, 12, 3))])
    await store.insert_ignore_batch([_p(d=date(2026, 12, 7), source="quote")])
    await store.upsert_batch([_p(code="000218", d=date(2026, 12, 4), kind="nav", source="pingzhongdata")])
    await store.insert_ignore_batch([_p(code="003376", d=date(2026, 12, 7), kind="nav", source="quote")])

    latest = await store.latest_authoritative_dates(["510300", "000218", "003376", "999999"])

    assert latest == {"510300": date(2026, 12, 3), "000218": date(2026, 12, 4)}
    assert await store.latest_authoritative_dates([]) == {}
```

`tests/unit/test_asset_history_service.py` 的 `TestBackfill` 里追加：

```python
    async def test_backfill_incremental_starts_each_asset_from_its_latest_authoritative_date(self):
        """增量：净值/K 线两条路径都从各自最新权威日（含）起补；库里没有的代码退回 since。"""
        svc = _make_service(kline={date(2026, 12, 5): 2.0})
        latest = date(2026, 12, 4)
        svc._store.latest_authoritative_dates = AsyncMock(return_value={"007605": latest, "159612": latest})
        since = date(2021, 12, 7)

        result = await svc.backfill([_asset("007605"), _asset("159612"), _asset("003376")], since=since, incremental=True)

        assert result == {"007605": 0, "159612": 1, "003376": 0}
        svc._store.latest_authoritative_dates.assert_awaited_once_with(["007605", "159612", "003376"])
        assert [c.args[1] for c in svc._fund_nav_source.fetch_nav_history.call_args_list] == [latest, since]
        assert svc._kline_scraper.fetch_daily_close.call_args.args[2] == latest
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_asset_price_history_store.py tests/unit/test_asset_history_service.py -q --tb=line`
Expected: 2 failed。store 用例：`AttributeError: 'AssetPriceHistoryStore' object has no attribute 'latest_authoritative_dates'`；backfill 用例：`unexpected keyword argument 'incremental'`。

- [ ] **Step 3: Implement（`src/fcli/history.py`）**

`AssetPriceHistoryStore`：在 `get_summary` 之后加 `latest_authoritative_dates`，签名和返回按 Interfaces；SQL 是按 `code` 分组的 `MAX(trade_date)`，条件 `code IN (…)` 且 `source != 'quote'`，占位符写法照 `get_summary`，日期用 `date.fromisoformat` 还原。

`backfill`：签名按 Interfaces；`starts = await self._store.latest_authoritative_dates([...]) if incremental else {}` 放在循环之前（查库失败直接抛给调用方，不吞）；循环里 `start = starts.get(asset.code, since)`，原来三处传 `since` 的地方（净值、K 线、K 线失败后的净值重试）改传 `start`；docstring 第一行的"全量回填"改掉，补一句增量语义。

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/unit/test_asset_price_history_store.py tests/unit/test_asset_history_service.py -q && python -m pytest tests/ -q`
Expected: `11 passed`，然后 `121 passed`。

- [ ] **Step 5: 全量验收**

```bash
rtk proxy ruff check --no-fix src/fcli tests --output-format concise | grep -E '^(src|tests)/' | sed -E 's/:[0-9]+:[0-9]+:/:/' | sort | uniq -c
rtk proxy ruff format --check src/fcli tests | grep 'Would reformat'
rtk proxy mypy --no-error-summary --no-pretty | grep -E ': error:' | cut -d: -f1 | sort | uniq -c
```

Expected: ruff 仍是基线 6 条；format 仍只报 `src/fcli/premium.py`；mypy 仍是基线 56 条。

- [ ] **Step 6: Commit**

```bash
git add src/fcli/history.py tests/unit/test_asset_price_history_store.py tests/unit/test_asset_history_service.py
git commit -m "feat(v6): backfill price/nav history incrementally from each code's latest row"
```

---

### Task 2: 溢价历史按代码增量

**Files:**
- Modify: `src/fcli/premium.py`（`ETFPremiumService.update_history` 42-60；`gather_premium_history` 177-197）
- Test: `tests/unit/test_etf_premium.py`（`FakePremiumStore`、`FakePremiumScraper` 各加一点，追加 1 条）

**Interfaces:**
- Produces: `ETFPremiumService.update_history(codes: list[str] | None = None, start_date: date | None = None, *, incremental: bool = False) -> list[ETFPremiumHistory]`——`incremental=True` 时每只的起点取 `get_latest(selected_codes)` 里该代码的 `trade_date`，取不到用 `begin_date`。
- Produces: `gather_premium_history(scraper, codes, start_date: date | None, start_by_code: dict[str, date] | None = None) -> list[ETFPremiumHistory]`——有该代码的日期就用它调 `scraper.fetch_history`，否则用 `start_date`。

- [ ] **Step 1: Write the failing test**

`FakePremiumStore.__init__` 加 `self.latest: list[ETFPremiumHistory] = []`，类里加：

```python
    async def get_latest(self, codes: list[str]) -> list[ETFPremiumHistory]:
        return self.latest
```

`FakePremiumScraper.__init__` 加 `self.starts: dict[str, date | None] = {}`，`fetch_history` 里在 `return` 之前记 `self.starts[code] = start_date`。

文件末尾追加：

```python
async def test_update_history_incremental_starts_each_code_from_its_latest_record(monkeypatch):
    """增量：每只从溢价表里自己的最新记录那天（含）起拉；库里没有的代码退回 start_date；默认不增量。"""
    latest = date(2026, 12, 3)
    start = date(2021, 12, 7)
    store = FakePremiumStore()
    store.latest = [
        ETFPremiumHistory(etf_code="159612", etf_name="标普", trade_date=latest, close_price=2.0, nav=1.9, premium_rate=5.0)
    ]
    scraper = FakePremiumScraper()
    service = ETFPremiumService(store=store, scraper=scraper, default_codes=["159612", "159659"])
    monkeypatch.setattr(service, "_build_asset", lambda code: object())

    await service.update_history(start_date=start, incremental=True)
    assert scraper.starts == {"159612": latest, "159659": start}

    await service.update_history(start_date=start)
    assert scraper.starts == {"159612": start, "159659": start}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_etf_premium.py -q --tb=line`
Expected: 1 failed，`unexpected keyword argument 'incremental'`。

- [ ] **Step 3: Implement（`src/fcli/premium.py`）**

`update_history`：签名按 Interfaces；`begin_date` 算出来之后加 `start_by_code`（`incremental` 为真时从 `get_latest` 的结果取 `{etf_code: trade_date}`，否则 `{}`），传给 `gather_premium_history`；docstring 补一句增量语义。

`gather_premium_history`：加 `start_by_code` 参数，循环里按 Interfaces 选起点。

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/unit/test_etf_premium.py -q && python -m pytest tests/ -q`
Expected: `9 passed`，然后 `122 passed`。

- [ ] **Step 5: 全量验收**

Task 1 Step 5 的三条命令，Expected 相同。另外：

```bash
rtk proxy ruff format --diff src/fcli/premium.py | grep -cE '^[+-][^+-]'
```

Expected: 与基线相同的行数（差异仍只有 `default_codes` 那一处 return，不涉及新增行）。

- [ ] **Step 6: Commit**

```bash
git add src/fcli/premium.py tests/unit/test_etf_premium.py
git commit -m "feat(v6): update ETF premium history incrementally from each code's latest record"
```

---

### Task 3: 接线、门控、文案、文档

**Files:**
- Modify: `src/fcli/cli.py`（`_sync_history` 149-154；门控里的调用 181；`_auto_refresh` 293-320；`--refresh` 帮助文案 43）
- Test: `tests/unit/test_watchlist_cmd.py`（`TestAutoRefresh` 第一条改写）、`tests/unit/test_sync_gate.py`（`test_sync_gate_matrix_and_isolation` 的桩和第 5 步）
- Docs: `AGENTS.md`（13、67 行）、`README.md`（15 行）

**Interfaces:**
- Consumes: Task 1 的 `backfill(..., incremental=)`；Task 2 的 `update_history(..., incremental=)`。
- Produces: `_auto_refresh(assets: list[Asset], *, full: bool = False) -> list[str]`、`_sync_history(assets: list[Asset], *, full: bool = False) -> int`。

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_watchlist_cmd.py` 的 `TestAutoRefresh` 第一条整个换成：

```python
    async def test_auto_refresh_incremental_by_default_full_on_demand(self, monkeypatch, mock_presenter):
        """fin 到期同步：两类都按代码增量，起点兜底仍是 5 年前；full=True 才全量重拉。"""
        from datetime import date

        from fcli import cli
        from fcli.models import Asset

        assets = [
            Asset(code="159659", api_code="159659", name="纳指", market="CN", type="FUND"),
            Asset(code="003376", api_code="003376", name="场外债", market="CN", type="FUND"),
        ]
        calls = {}

        async def _upd(codes, start_date=None, *, incremental=False):
            calls["premium"] = (codes, start_date, incremental)
            return []

        async def _bf(assets_, since=None, *, incremental=False):
            calls["backfill"] = (sorted(a.code for a in assets_), since, incremental)
            return {}

        monkeypatch.setattr(cli.premium_service, "update_history", _upd)
        monkeypatch.setattr(cli.history_service, "backfill", _bf)
        five_years = date.today().replace(year=date.today().year - 5)

        await cli._auto_refresh(assets)

        assert calls["premium"] == (["159659"], five_years, True)  # 只场内 ETF
        assert calls["backfill"] == (["003376", "159659"], five_years, True)  # 全部资产

        await cli._auto_refresh(assets, full=True)

        assert calls["premium"][2] is False and calls["backfill"][2] is False
```

`tests/unit/test_sync_gate.py` 的 `test_sync_gate_matrix_and_isolation` 里，桩改成：

```python
    async def _ok_refresh(assets, *, full=False):
        calls.append("history:full" if full else "history")
        return []
```

第 5 步的断言改成：

```python
        assert calls == ["history:full", "treasury", "valuation"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_watchlist_cmd.py tests/unit/test_sync_gate.py -q --tb=line`
Expected: 2 failed。`_auto_refresh` 用例：`assert (['159659'], <5 年前>, False) == (['159659'], <5 年前>, True)`；门控用例第 5 步：`['history', 'treasury', 'valuation'] == ['history:full', ...]`。

- [ ] **Step 3: Implement**

`src/fcli/cli.py`：

- `_sync_history` 加 `*, full: bool = False`，转给 `_auto_refresh(assets, full=full)`；docstring 补"full=True 全量重拉，否则按代码增量"。
- 门控里 `_sync_history(assets)` 改成 `_sync_history(assets, full=force)`。
- `_auto_refresh` 加 `*, full: bool = False`；两处服务调用各加 `incremental=not full`，`start_date`/`since` 仍传 `five_years_ago`；docstring 换成：

```python
    """fin 一条命令的历史自愈：watchlist ETF 溢价 + 全资产价格/净值历史。

    默认按代码增量（从本地库该代码最新一条权威数据那天起补，库里没有的回填 5 年）；
    full=True 全量重拉 5 年（fin --refresh 的修复路径）。
    全部 upsert 幂等（重复跑只补新日期）。返回失败说明（空 = 全部成功）；
    单步失败不抛（R12：由同步门控写进汇总行，行情照常展示）。
    """
```

- `--refresh` 的 help 改成 `强制刷新国债、估值、ETF 溢价与历史净值（历史全量重拉 5 年）`。

文档：

- `AGENTS.md` 13 行注释改成 `# 强制刷新国债/估值/ETF 溢价与历史净值（绕过 TTL，历史全量重拉 5 年）`；67 行那条末尾追加 `；溢价与价格/净值历史**按代码增量**（起点 = 本地库该代码最新一条权威数据的日期，含当日；行情快照行不算），\`fcli --refresh\` 才全量重拉 5 年`。
- `README.md` 15 行注释改成 `# 强制刷新低频数据（历史平时按代码增量；本命令全量重拉 5 年）`。

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/unit/test_watchlist_cmd.py tests/unit/test_sync_gate.py -q && python -m pytest tests/ -q`
Expected: `18 passed`，然后 `122 passed`。

- [ ] **Step 5: 全量验收**

Task 1 Step 5 的三条命令，Expected 相同。

真实运行（本地库副本，不碰 `~/.fcli`）：把权威行打上哨兵值，跑一遍到期同步，再跑一遍 `--refresh`。

```bash
TMP=$(mktemp -d) && mkdir "$TMP/fcli" && cp ~/.fcli/watchlist.json "$TMP/fcli/" && python3 - "$TMP/fcli/fcli.db" <<'EOF'
import sqlite3, sys
from datetime import date

src = sqlite3.connect("/Users/ganjie/.fcli/fcli.db")
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)
src.close()
five_years = date.today().replace(year=date.today().year - 5).isoformat()
with dst:
    dst.execute("UPDATE asset_price_history SET price = -1 WHERE source != 'quote' AND trade_date >= ?", (five_years,))
    dst.execute("UPDATE etf_premium_history SET premium_rate = -999 WHERE trade_date >= ?", (five_years,))
dst.close()
EOF
FCLI_DATA_DIR="$TMP/fcli" FCLI_SYNC_TTL=0 PYTHONPATH=src python -m fcli > "$TMP/run1.txt" 2>&1; echo "exit=$?"
FCLI_DATA_DIR="$TMP/fcli" PYTHONPATH=src python -m fcli --refresh > "$TMP/run2.txt" 2>&1; echo "exit=$?"
```

跑完对副本查两件事（`sqlite3` 或 python 都行）：第一遍之后，每只代码"最新权威日当天及之后"的哨兵行数为 0，更早的行仍是哨兵；溢价表同理。第二遍之后，两张表的哨兵行数都是 0。两次 `exit=0`。

- [ ] **Step 6: Commit**

```bash
git add src/fcli/cli.py tests/unit/test_watchlist_cmd.py tests/unit/test_sync_gate.py AGENTS.md README.md
git commit -m "feat(v6): fin sync refreshes history incrementally; --refresh re-pulls 5 years"
```

---

## 收尾

- 代码审查按所选的执行方式进行。
- **不合并**：`worktree-fin-local-cache` 要不要并进 main，问用户后再做。
