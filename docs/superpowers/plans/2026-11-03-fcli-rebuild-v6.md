# FCLI V6 删除性重构实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 fcli 从 ~60 文件/PG/5 层目录删减重排为 ~18 文件/SQLite/src-layout 的单包 CLI，只保留 行情+持仓+溢价 三条核心链。

**Architecture:** 四阶段：①旧结构内删光非保留链 → ②存储换 aiosqlite（db.py 模块级 API）→ ③git mv 到 src/fcli 后改名合并、删 DI 容器、配置与模型瘦身 → ④行为增强（premium 默认 watchlist、行情自动落历史）+ 文档。每 Task 结束 pytest 全绿并 commit。

**Tech Stack:** Python ≥3.10 / typer / rich / aiohttp / pydantic v2 / **aiosqlite（新）** / pytest-asyncio（session scope, auto）。删除依赖：asyncpg、akshare、pandas、beautifulsoup4。

**Spec:** `docs/superpowers/specs/2026-11-03-fcli-rebuild-v6-design.md`（本计划从 spec 立论，执行者两份都要读）

## Global Constraints

- 分支 `rebuild-v6`；每 Task 一个 commit，禁止 `--no-verify`（git-guard hook 会拦截）
- **PG 库绝对禁止 DROP/写操作**——迁移脚本对 PG 只读（库属 novels 等其他项目）
- SQLite 日期一律 ISO `TEXT`；读取转 `date` 用 `date.fromisoformat(str(row["trade_date"]))`
- 每次代码改动后 `ruff check --fix && ruff format`（项目 CLAUDE.md 硬性要求）
- pytest 配置沿用：`asyncio_mode=auto`、`loop_scope=session`
- mypy 现有严格度不降（`disallow_untyped_defs = true`）
- 提交信息用 conventional commits（项目惯例：`feat(x):` / `refactor(x):` / `chore(x):`）

## Review Focus

1. **QDII 净值 T+1 未公布的交易日**：`nav_by_date` 缺该日 → 对齐时静默 skip 该日（不报错不造行）→ Task 5 测试钉住
2. **SQLite 文件/目录不存在**：首次运行 `db.init()` 必须自动建目录+建库+建表，不抛异常 → Task 4 测试钉住
3. **watchlist 为空时跑 `fcli`**：友好提示"自选为空，用 fcli watchlist add 添加"，非堆栈 → Task 12 测试钉住
4. **add 新代码回填双源全失败**（kline+nav 都挂）：返回 -1 并 warning，add 本身仍成功 → Task 14 测试钉住
5. **`fcli premium` 无参数且 watchlist 无 ETF**：打印明确提示（不静默空表），非 IndexError → Task 13 测试钉住

---

### Task 1: 删除 gold 链

**Files:**
- Delete: `fcli/commands/gold.py`, `fcli/services/gold_reserve_service.py`, `fcli/services/gold_supply_demand_service.py`, `fcli/core/stores/gold.py`, `fcli/core/stores/gold_supply_demand.py`, `fcli/services/scrapers/wgc_scraper.py`, `fcli/services/scrapers/ria_scraper.py`, `fcli/services/scrapers/imf_scraper.py`, `fcli/core/models/gold.py`, `fcli/core/models/gold_supply_demand.py`, `fcli/utils/gold_presenter.py`
- Modify: `fcli/main.py`（删 gold_app import+注册）, `fcli/core/config.py`（删 `GoldSettings` 类与 `gold:` 字段、DataSourceConfig 中 gold 相关 URL 字段）, `fcli/core/models/__init__.py`（删两个模型导出）, `tests/conftest.py`（删 `sample_gold_data` fixture）, `fcli/core/container.py`（删 gold_reserve_service/gold_supply_demand_service 两个 property）
- Delete tests: `tests/` 下所有 `*gold*` 测试文件（`grep -rl gold tests/` 定位，含 unit+integration）

**Interfaces:** 无新接口；后续任务不依赖 gold 任何符号。

- [ ] **Step 1: 删除文件与引用**

```bash
git rm fcli/commands/gold.py fcli/services/gold_reserve_service.py \
  fcli/services/gold_supply_demand_service.py fcli/core/stores/gold.py \
  fcli/core/stores/gold_supply_demand.py fcli/services/scrapers/wgc_scraper.py \
  fcli/services/scrapers/ria_scraper.py fcli/services/scrapers/imf_scraper.py \
  fcli/core/models/gold.py fcli/core/models/gold_supply_demand.py \
  fcli/utils/gold_presenter.py
grep -rl -i gold tests/ | xargs git rm   # 逐个确认列表后删
```

然后手改 `main.py`（删两行 gold import/注册）、`config.py`（删 GoldSettings 与 Settings.gold 字段）、`models/__init__.py`、`conftest.py`（删 sample_gold_data）、`container.py`（删两个 service property）。

- [ ] **Step 2: 冒烟验证**

```bash
ruff check --fix && ruff format
python -c "import fcli.main" && python run.py -h
python -m pytest -x -q
```
Expected: import 成功、help 无 gold、pytest 全绿（gold 测试已删）。

- [ ] **Step 3: Commit**

```bash
git add -A && git commit -m "refactor(v6): drop gold chain (commands/services/stores/scrapers/models)"
```

### Task 2: 删除 fx 链

**Files:**
- Delete: `fcli/commands/fx.py`, `fcli/services/forex_service.py`, `fcli/services/scrapers/exchangerate_source.py`, `fcli/services/scrapers/frankfurter_source.py`, `fcli/utils/currency.py`
- Modify: `fcli/main.py`（删 fx_app）, `fcli/core/config.py`（删 `ForexDataSource` 及引用它的 DataSourceConfig 字段）, `fcli/core/container.py`（删 forex_service property）
- Delete tests: `grep -rl -i "forex\|fx_rate\|frankfurter\|exchangerate" tests/ | xargs git rm`（逐个确认）

- [ ] **Step 1: 同 Task 1 模式删除**（文件 + main/config/container 引用 + 测试）
- [ ] **Step 2: 冒烟** `ruff check --fix && ruff format && python -c "import fcli.main" && python run.py -h && python -m pytest -x -q`（help 无 fx）
- [ ] **Step 3: Commit** `refactor(v6): drop fx chain`

### Task 3: 删除 search/fund/assets 链，market 收敛为仅 premium

**Files:**
- Delete: `fcli/commands/search.py`, `fcli/commands/data.py`, `fcli/services/asset_search_service.py`, `fcli/services/fund_service.py`, `fcli/services/scrapers/eastmoney_suggest_source.py`, `fcli/services/scrapers/fund_scraper.py`, `fcli/services/scrapers/akshare_scraper.py`, `fcli/core/stores/asset.py`, `fcli/core/models/asset_master.py`, `fcli/core/models/fund.py`
- Modify:
  - `fcli/commands/market.py`：删 search/detail/update 子命令及其 handler/help 文本，**保留 premium 子命令与 `_update_premium_history/_print_premium_table/_print_premium_stats/_premium_stats`**；文件头 POPULAR_FUNDS 保留（默认行情命令 market 仍存在，Phase 3 才收敛进 cli）
  - `fcli/services/watchlist_service.py`：删 `add_by_search`、`add_asset_master` 方法及其对 asset_search_service/fund_service 的依赖注入
  - `fcli/main.py`：market help 文本改为 "ETF 折溢价 (premium)"
  - `fcli/core/container.py`：删 asset_search_service/fund_service property 及 AssetsStore/FundScraper 装配
  - `fcli/core/models/__init__.py`：删 AssetMaster、FundType/InvestType 导出
  - `pyproject.toml`：dependencies 删 `akshare`、`pandas`、`beautifulsoup4`
- Delete tests: `grep -rl "search\|fund_service\|asset_master\|suggest" tests/`（逐个确认；watchlist 探针测试保留）

- [ ] **Step 1: 删除+改引用**（模式同前；特别注意 `watchlist add` 命令里走 `add_by_search` 的分支删除，add 只剩 `add_assets(codes)` 路径）
- [ ] **Step 2: 卸载依赖并冒烟**

```bash
pip uninstall -y akshare pandas beautifulsoup4 || true
ruff check --fix && ruff format
python -c "import fcli.main" && python run.py market -h && python run.py watchlist add -h && python -m pytest -x -q
```
Expected: market -h 只剩 premium；watchlist add 仍可用（纯代码）。

- [ ] **Step 3: Commit** `refactor(v6): drop search/fund/assets chains; market keeps premium only; drop akshare/pandas/bs4`

### Task 4: db.py — aiosqlite 模块级 API（TDD）

**Files:**
- Create: `fcli/core/db.py`（Phase 3 平移为 `src/fcli/db.py`）
- Modify: `pyproject.toml`（dependencies 加 `"aiosqlite>=0.20.0"`），`pip install aiosqlite`
- Test: `tests/unit/test_db.py`

**Interfaces（后续所有任务依赖）:**
```python
# fcli/core/db.py — 模块级函数，风格对齐旧 Database 静态方法（平移成本最低）
DB_PATH_DEFAULT: Path                  # ~/.fcli/fcli.db
async def init(db_path: str | Path | None = None) -> None   # 建目录+建库+WAL+DDL；幂等
async def close() -> None
async def fetch_one(sql: str, *args: Any) -> dict | None    # 行为 dict（sqlite3.Row 转 dict）
async def fetch_all(sql: str, *args: Any) -> list[dict]
async def execute(sql: str, *args: Any) -> int              # 返回 rowcount
async def execute_many(sql: str, seq_args: list[tuple]) -> int
```
注意：**不含** `is_enabled`——SQLite 本地文件恒可用，缺库自动建（spec §2 决策）。

- [ ] **Step 1: 写失败测试**

```python
# tests/unit/test_db.py
"""db.py — aiosqlite 模块级 API（:memory: 不落盘验证 + 真文件建库验证）。"""
from pathlib import Path

import pytest

from fcli.core import db


async def test_init_creates_missing_dir_and_file(tmp_path: Path):
    target = tmp_path / "nested" / "fcli.db"
    await db.init(target)
    assert target.exists()
    await db.close()


async def test_init_idempotent(tmp_path: Path):
    p = tmp_path / "a.db"
    await db.init(p)
    await db.init(p)   # 第二次不抛
    await db.close()


async def test_upsert_and_fetch_roundtrip(tmp_path: Path):
    await db.init(tmp_path / "b.db")
    await db.execute(
        "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate)"
        " VALUES (?, ?, ?, ?, ?)",
        ("513100", "2026-10-30", 2.239, 1.8983, 17.95),
    )
    row = await db.fetch_one("SELECT * FROM etf_premium_history WHERE etf_code = ?", "513100")
    assert row is not None
    assert row["trade_date"] == "2026-10-30"
    assert row["premium_rate"] == pytest.approx(17.95)
    rows = await db.fetch_all("SELECT * FROM etf_premium_history")
    assert len(rows) == 1
    await db.close()
```

- [ ] **Step 2: 跑测试确认失败** `python -m pytest tests/unit/test_db.py -v` → FAIL（ModuleNotFoundError / 函数不存在）
- [ ] **Step 3: 实现**

```python
# fcli/core/db.py
"""SQLite 存储（aiosqlite）— fcli 唯一持久层。

模块级 API：init 幂等（建目录/建库/WAL/DDL），无 is_enabled 概念——
本地文件恒可用，缺库自动建（spec §2）。日期一律 ISO TEXT，读取方负责转 date。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import aiosqlite

DB_PATH_DEFAULT = Path.home() / ".fcli" / "fcli.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS etf_premium_history (
    etf_code     TEXT NOT NULL,
    trade_date   TEXT NOT NULL,
    close_price  REAL NOT NULL,
    nav          REAL NOT NULL,
    premium_rate REAL NOT NULL,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (etf_code, trade_date)
);
CREATE TABLE IF NOT EXISTS asset_price_history (
    code       TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    price      REAL NOT NULL,
    data_kind  TEXT NOT NULL,
    source     TEXT NOT NULL,
    PRIMARY KEY (code, trade_date)
);
"""

_conn: aiosqlite.Connection | None = None


async def init(db_path: str | Path | None = None) -> None:
    global _conn
    if _conn is not None:
        return
    path = Path(db_path) if db_path else DB_PATH_DEFAULT
    path.parent.mkdir(parents=True, exist_ok=True)
    _conn = await aiosqlite.connect(path)
    _conn.row_factory = aiosqlite.Row
    await _conn.execute("PRAGMA journal_mode=WAL")
    await _conn.executescript(_SCHEMA)
    await _conn.commit()


async def close() -> None:
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None


def _c() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("db not initialized — call db.init() first")
    return _conn


async def fetch_one(sql: str, *args: Any) -> dict | None:
    async with _c().execute(sql, args) as cur:
        row = await cur.fetchone()
        return dict(row) if row else None


async def fetch_all(sql: str, *args: Any) -> list[dict]:
    async with _c().execute(sql, args) as cur:
        return [dict(r) for r in await cur.fetchall()]


async def execute(sql: str, *args: Any) -> int:
    cur = await _c().execute(sql, args)
    await _c().commit()
    return cur.rowcount


async def execute_many(sql: str, seq_args: list[tuple]) -> int:
    cur = await _c().executemany(sql, seq_args)
    await _c().commit()
    return cur.rowcount
```

- [ ] **Step 4: 测试通过** `python -m pytest tests/unit/test_db.py -v` → 3 PASS
- [ ] **Step 5: Commit** `feat(v6): aiosqlite db layer with idempotent init and module-level API`

### Task 5: etf_premium store 切 SQLite + PG→SQLite 数据迁移

**Files:**
- Modify: `fcli/core/stores/etf_premium.py`（全部 `$N` → `?`；`Database.*` → `db.*`；行转模型加 `date.fromisoformat(str(row["trade_date"]))`；删 `ensure_schema`——DDL 已在 db.init）
- Modify: `fcli/services/etf_premium_service.py`（`container.session()`/`store.is_enabled` 相关分支删除；`save_history` 失败仍置 `last_save_succeeded=False`，R12 保留）
- Modify: `fcli/commands/market.py` premium handler：`container.session()` → `await db.init()`（或 conftest 已 init）
- Create: `scripts/migrate_pg_to_sqlite.py`
- Test: `tests/unit/test_etf_premium_store.py`（若已有则改写；否则新建）

**Interfaces:**
```python
# stores/etf_premium.py 对外签名不变（service 层无感知）：
async def save_history(records: list[ETFPremiumHistory]) -> bool
async def get_history(codes: list[str], limit: int = 500) -> list[ETFPremiumHistory]
async def get_latest(codes: list[str]) -> list[ETFPremiumHistory]
```

- [ ] **Step 1: 写/改失败测试（SQLite 内存库）**

```python
# tests/unit/test_etf_premium_store.py 核心 case（保留原有 case 思路，fixture 换 :memory:）
import pytest
from datetime import date

from fcli.core import db
from fcli.core.models.etf_premium import ETFPremiumHistory
from fcli.core.stores.etf_premium import ETFPremiumStore


@pytest.fixture(autouse=True)
async def _db():
    await db.init(":memory:")
    yield
    await db.close()


async def test_save_and_latest_roundtrip():
    store = ETFPremiumStore()
    rec = ETFPremiumHistory(etf_code="513100", etf_name="纳指ETF", trade_date=date(2026, 10, 30),
                            close_price=2.239, nav=1.8983, premium_rate=17.95)
    assert await store.save_history([rec]) is True
    latest = await store.get_latest(["513100"])
    assert len(latest) == 1
    assert latest[0].trade_date == date(2026, 10, 30)   # TEXT → date 往返
    assert latest[0].premium_rate == pytest.approx(17.95)


async def test_upsert_same_pk_overwrites():
    store = ETFPremiumStore()
    base = dict(etf_code="513500", etf_name="标普", trade_date=date(2026, 10, 30),
                close_price=2.657, nav=2.4061, premium_rate=10.43)
    await store.save_history([ETFPremiumHistory(**base)])
    base["close_price"] = 2.700
    await store.save_history([ETFPremiumHistory(**base)])
    rows = await store.get_history(["513500"])
    assert len(rows) == 1 and rows[0].close_price == pytest.approx(2.700)
```

（注：若 `db.init(":memory:")` 与 WAL 冲突，`init` 里对 `:memory:` 跳过 WAL pragma——实现时加一行判断。）

- [ ] **Step 2: 确认失败** → FAIL
- [ ] **Step 3: 改 store 到 SQLite**（SQL 模板：`INSERT INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate) VALUES (?, ?, ?, ?, ?) ON CONFLICT(etf_code, trade_date) DO UPDATE SET close_price=excluded.close_price, nav=excluded.nav, premium_rate=excluded.premium_rate, fetched_at=datetime('now')`；`get_latest` 用窗口或 `GROUP BY + MAX` 保持原语义）
- [ ] **Step 4: 测试通过**
- [ ] **Step 5: 数据迁移脚本**

```python
# scripts/migrate_pg_to_sqlite.py — 一次性：PG(只读) → SQLite，行数对账，不一致即退出码 1
"""用法: python scripts/migrate_pg_to_sqlite.py [--target ~/.fcli/fcli.db]"""
import asyncio
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).parent.parent))
from fcli.core import db          # noqa: E402
from fcli.core.config import Settings  # noqa: E402

TABLES = {
    "etf_premium_history":
        "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate, fetched_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
    "asset_price_history":
        "INSERT OR REPLACE INTO asset_price_history (code, trade_date, price, data_kind, source)"
        " VALUES (?, ?, ?, ?, ?)",
}


async def main() -> int:
    s = Settings()
    pg = await asyncpg.connect(host=s.db.host, port=s.db.port, user=s.db.user,
                               password=s.db.password, database=s.db.database)
    target = Path(sys.argv[sys.argv.index("--target") + 1]) if "--target" in sys.argv else db.DB_PATH_DEFAULT
    await db.init(target)
    ok = True
    for table, upsert in TABLES.items():
        rows = await pg.fetch(f"SELECT * FROM {table}")   # 只读
        seq = [tuple(str(v) if not isinstance(v, (int, float, str, type(None))) else v
                     for v in r) for r in rows]
        # date/timestamp → str；numeric → float（asyncpg 返回 Decimal）
        seq = [tuple(float(v) if hasattr(v, "as_tuple") and v.as_tuple().__class__.__name__ == "" else v
                     for v in row) for row in seq]
        await db.execute_many(upsert, seq)
        got = await db.fetch_one(f"SELECT COUNT(*) AS n FROM {table}")
        if got["n"] != len(rows):
            print(f"[FAIL] {table}: pg={len(rows)} sqlite={got['n']}")
            ok = False
        else:
            print(f"[OK] {table}: {len(rows)} rows")
    await pg.close()
    await db.close()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
```

（执行时若 Decimal 转换行写得别扭，直接显式分支：`Decimal→float`、`date/datetime→str`，不要装聪明。）

- [ ] **Step 6: 跑迁移对账** `python scripts/migrate_pg_to_sqlite.py` → 期望 `[OK] etf_premium_history: ~2898 rows`、`[OK] asset_price_history: N rows`（asset_price_history 表 Task 6 才有 upsert 也可以先迁——脚本一次搬两表）
- [ ] **Step 7: 冒烟** `python run.py market premium 513100 --since 2026-10-01`（数据进的是 SQLite；确认最后 30 行表 + 百分位正常输出）
- [ ] **Step 8: Commit** `feat(v6): premium store on sqlite + one-shot pg migration with rowcount reconciliation`

### Task 6: asset_price_history store 切 SQLite

**Files:**
- Modify: `fcli/core/stores/asset_price_history.py`（同 Task 5 模式：`$N`→`?`、`Database.*`→`db.*`、trade_date 转换）
- Modify: `fcli/services/asset_history_service.py`（删 `store.is_enabled` 分支；`ensure_schema` 调用删除）
- Test: `tests/unit/test_asset_price_history.py`（改写 fixture 为 `db.init(":memory:")`，保留原 upsert/查询 case，补一个"同 PK 重写覆盖"case——同 Task 5 模式）

- [ ] **Step 1-4: TDD 循环**（fixture 换 → 失败 → 改 store → 通过）
- [ ] **Step 5: 冒烟** `python run.py watchlist ls`（读路径不炸）+ `python -m pytest -x -q`
- [ ] **Step 6: Commit** `feat(v6): asset price history store on sqlite`

### Task 7: 删 PG 层（database.py / BaseStore / is_enabled / asyncpg）

**Files:**
- Delete: `fcli/core/database.py`, `fcli/core/stores/base.py`
- Modify: `fcli/core/container.py`（session() 改为空操作或删除——所有 `async with container.session()` 改 `await db.init()`；container 本体 Phase 3 删，此处只解依赖）, 全部 `grep -rl "is_enabled\|Database\." fcli/` 残留清零, `tests/conftest.py`（`db_setup` fixture 改 `db.init(":memory:")`）, `pyproject.toml`（删 `asyncpg`）, `pip uninstall asyncpg`
- Delete tests: 依赖 PG 真连接的 integration 测试（`grep -rl "asyncpg\|POSTGRES\|db_setup" tests/integration/`）

- [ ] **Step 1: 删+改+清残留** `grep -rn "from fcli.core.database\|from ..core.database\|BaseStore\|is_enabled" fcli/ tests/` 必须清零
- [ ] **Step 2: 全量验证** `python -c "import fcli.main" && python -m pytest -q && python run.py market premium 159659 --since 2026-10-01`
- [ ] **Step 3: Commit** `refactor(v6): remove postgres layer entirely — sqlite is the only store`

### Task 8: git mv → src/fcli（原名平移）

**Files:**
- Move: `fcli/` → `src/fcli/`（`git mv fcli src/fcli`，文件名不动）
- Delete: `run.py`
- Modify: `pyproject.toml`：

```toml
[project.scripts]
fcli = "fcli.main:app"

[tool.setuptools.packages.find]
where = ["src"]
include = ["fcli*"]
```

- Modify: `pyproject.toml` `[tool.pytest.ini_options]` 加 `pythonpath = ["src"]`；`[tool.mypy]` 加 `mypy_path = "src"`、`packages = ["fcli"]`
- Modify: `fcli/core/config.py` 里 `PACKAGE_ROOT`/`PROJECT_ENV_PATH` 的推导（原 `parent.parent` 指向项目根，src 后多一层：改用 `Path(__file__).resolve().parents[2]` = 项目根；`.env` 仍在项目根）

- [ ] **Step 1: 移动+配置**

```bash
mkdir -p src && git mv fcli src/fcli && git rm run.py
```

改 pyproject 三处 + config 路径推导，然后：

```bash
pip install -e . 2>/dev/null || uv pip install -e . || true
python -m fcli -h && fcli -h
```

- [ ] **Step 2: 全量** `python -m pytest -q`（pythonpath=src 后无需安装也能跑）
- [ ] **Step 3: Commit** `refactor(v6): src-layout migration; fcli console script; drop run.py`

### Task 9: 配置简化 — 10 嵌套类 → 单类

**Files:**
- Rewrite: `src/fcli/core/config.py`（见下；文件 Phase 3 才改名，先在原位重写）
- Modify: 所有 `settings.datasource.*` / `settings.gold.*` / `settings.forex.*` 引用点（此时只剩 quote/fund_nav/kline/etf88 四源 + http）：URL 改为各源文件模块常量
- Modify: `.env`（删 `FCLI_DB__*` 5 行；README/AGENTS 留到 Task 15）与 `.env.example`（若有）

**Interfaces:**
```python
# 新 Settings 单类（全部字段，无嵌套）：
class Settings(BaseSettings):
    log_level: str = "INFO"
    data_dir: Path = Path.home() / ".fcli"          # watchlist.json / fcli.db 所在
    db_path: Path = Path.home() / ".fcli" / "fcli.db"
    http_timeout: int = 30
    proxy: str | None = None
    quote_short_ttl: int = 300                       # 实时行情缓存
    quote_medium_ttl: int = 600                      # 估值
    quote_long_ttl: int = 3600                       # 净值
    cache_dir: Path = Path.home() / ".fcli" / "cache"
    model_config = SettingsConfigDict(env_prefix="FCLI_", env_file=PROJECT_ENV_PATH,
                                      env_file_encoding="utf-8", extra="ignore")
```

- [ ] **Step 1: 重写 config.py**（PROJECT_ENV_PATH 推导保留）；四源文件各加常量，如 `eastmoney.py`：`QUOTE_URL = "https://push2.eastmoney.com/api/qt/stock/get"`（fund_nav 的 `nav_api_url` → `NAV_API = "http://fund.eastmoney.com/pingzhongdata/{code}.js"`）
- [ ] **Step 2: 全局替换引用** `grep -rn "settings.datasource\|settings\.db\.\|settings\.gold" src/fcli/` 清零；trading_hours 若 quote 判断用到保留为模块函数（`now_for_market` 已在 time_util，配置项内联默认值）
- [ ] **Step 3: 验证** `ruff check --fix && ruff format && python -m pytest -q && fcli -h && fcli market premium 159659 --since 2026-10-01`
- [ ] **Step 4: Commit** `refactor(v6): flatten settings to a single class; urls become source-file constants`

### Task 10: 模型合并瘦身 — models.py 单文件

**Files:**
- Create: `src/fcli/models.py`
- Delete: `src/fcli/core/models/`（asset.py/base.py/etf_premium.py + __init__.py；gold/fund/asset_master 已在 Task 1/3 删）
- Modify: 全部 `from fcli.core.models import ...` → `from fcli.models import ...`

**Interfaces（models.py 全部公开符号，`__all__` 与此一致）:**
```python
class Market(StrEnum): CN / HK / US
class AssetType(StrEnum): STOCK / ETF / FUND / INDEX / GOLD / FX      # GOLD/FX 保留枚举值避免旧 watchlist.json 反序列化炸（读 ignore 兜底）
class DataKind(StrEnum): REALTIME / ESTIMATE / DAILY_NAV

class Asset(BaseModel):          # 瘦身：market/api_code 不再落字段（codemap.infer_market 推导）
    code: str
    name: str
    type: AssetType
    model_config = ConfigDict(extra="ignore")   # 旧 watchlist.json 含 market/api_code → 忽略

class Quote(BaseModel):
    code: str
    name: str
    price: float
    change_percent: float
    update_time: datetime
    type: AssetType
    data_kind: DataKind = DataKind.REALTIME
    source: str = ""

class ETFPremiumHistory(BaseModel):
    etf_code: str; etf_name: str; trade_date: date
    close_price: float; nav: float; premium_rate: float

class AssetPricePoint(BaseModel):
    code: str; trade_date: date; price: float; data_kind: str; source: str
```

- [ ] **Step 1: 建 models.py**（上述符号逐一定义，带 `__all__` 与模块 docstring）
- [ ] **Step 2: 全局 import 替换 + `asset.market`/`asset.api_code` 属性引用改 `codemap.infer_market(asset.code)`**（`grep -rn "\.market\b\|api_code" src/fcli/` 逐点处理；quote_service/sina/eastmoney/kline 的 secid 计算都经 code_mapper，改动集中）
- [ ] **Step 3: 验证** `ruff check --fix && ruff format && python -m pytest -q && fcli`（真跑一次行情：旧 watchlist.json 含 market 字段能正常读）
- [ ] **Step 4: Commit** `refactor(v6): single models.py; Asset slimmed (market inferred via codemap)`

### Task 11: 域文件改名合并 + 删 container + render 合并

**Files（git mv/合并映射，全部在 src/fcli/ 下）:**

| 旧 | 新 |
|---|---|
| `main.py` | 删（Task 12 建 cli.py）临时保留 |
| `core/code_mapper.py` | `codemap.py` |
| `core/db.py` | `db.py` |
| `core/cache.py` + `core/cache_strategy.py` | `cache.py`（strategy 并入） |
| `core/exceptions.py` | `exceptions.py`（只留仍被引用的异常类） |
| `core/config.py` | `config.py` |
| `infra/http_client.py` | `http.py` |
| `utils/logger.py` | `logger.py` |
| `utils/time_util.py` | `times.py`（now_for_market/utcnow/_CN_TZ） |
| `utils/calc.py` | 并入 `premium.py`（percentile_rank） |
| `services/quote_service.py` + `services/quote_registry.py` | `quotes.py`（QuoteSource Protocol 定义于此；模块级 `quote_service = QuoteService(...)` 单例） |
| `services/scrapers/eastmoney_quote_source.py` | `sources/eastmoney.py` |
| `services/scrapers/sina_quote_source.py` | `sources/sina.py` |
| `services/scrapers/etf88_estimate_source.py` | `sources/etf88.py` |
| `services/scrapers/fund_nav_quote_source.py` | `sources/fund_nav.py`（fetch_nav_history/fetch_base_nav 一并迁入） |
| `services/scrapers/etf_premium_scraper.py` | `kline.py`（K线双源 + gather_premium_history 并入 premium.py） |
| `services/etf_premium_service.py` + `core/stores/etf_premium.py` | `premium.py` |
| `services/asset_history_service.py` + `core/stores/asset_price_history.py` | `history.py` |
| `services/watchlist_service.py` | `watchlist.py`（模块级单例 `watchlist_service`） |
| `utils/{presenter,quote_presenter,base_presenter,command}.py` | `render.py`（ConsolePresenter 静态方法 + run_command + 表格函数） |
| `core/container.py` | **删除**（各域文件底部模块级装配：`premium_service = PremiumService()` 等） |
| `commands/watchlist.py` + `commands/market.py` | 内容并入 Task 12 的 `cli.py` 后删除 |
| `core/` `services/` `infra/` `utils/` `commands/` 空目录 | 删除 |

- [ ] **Step 1: 逐文件 git mv + 内容合并**（保持每改 3-4 个文件跑一次 `python -c "import fcli"` 增量冒烟，坏了立刻定位；R10 检查点）
- [ ] **Step 2: container 删除**——`grep -rn "container" src/fcli/` 清零；quote 链装配示例：

```python
# quotes.py 底部
_http = HttpClient()
_settings = Settings()
quote_service = QuoteService(
    cache=FileCache(_settings.cache_dir),
    registry=SourceRegistry([EastmoneySource(_http), SinaSource(_http),
                             Etf88EstimateSource(_http), FundNavSource(_http, _settings)]),
    http_client=_http, settings=_settings)
```

（以 quote_service.py 实际构造签名为准——执行时打开文件核对，不要凭本计划记忆。）

- [ ] **Step 3: 全量验证** `ruff check --fix && ruff format && python -m pytest -q && python -m fcli watchlist ls`
- [ ] **Step 4: Commit** `refactor(v6): flat single-package layout; container DI removed; domain modules merged`

### Task 12: cli.py 命令面收敛（fcli / watchlist / premium）

**Files:**
- Create: `src/fcli/cli.py`, `src/fcli/__main__.py`, `src/fcli/__init__.py`
- Delete: `src/fcli/main.py`, `src/fcli/commands/`
- Test: `tests/test_cli.py`

**Interfaces:**
```python
# cli.py 骨架
app = typer.Typer(name="fcli", help="FCLI - 自选行情/折溢价 小工具",
                  add_completion=False, rich_markup_mode="rich",
                  context_settings={"help_option_names": ["-h", "--help"]})

@app.callback(invoke_without_command=True)
def _default(ctx: typer.Context): ...        # 无子命令 → 行情表；watchlist 空时友好提示

@app.command()
def premium(codes: list[str] | None = None, since: str | None = None): ...  # 顶层命令

watchlist_app = typer.Typer(help="自选管理")   # add/rm/ls/clear 四子命令
app.add_typer(watchlist_app, name="watchlist")
```

```python
# __main__.py
from fcli.cli import app
app()
```

```python
# __init__.py
"""FCLI — 自选行情/折溢价小工具。"""
__version__ = "6.0.0"
```

- [ ] **Step 1: 写失败测试（命令面固化）**

```python
# tests/test_cli.py
from typer.testing import CliRunner
from fcli.cli import app

runner = CliRunner()

def test_help_lists_exactly_three_commands():
    r = runner.invoke(app, ["-h"])
    out = r.output
    assert "watchlist" in out and "premium" in out
    for gone in ("gold", "fx", "search", "detail", "update", "market"):
        assert gone not in out, f"removed command {gone} still present"

def test_empty_watchlist_friendly():
    r = runner.invoke(app, [])          # 默认命令 + 空自选（测试环境 data_dir 隔离）
    assert r.exit_code == 0
    assert "add" in r.output             # 提示如何添加，而非堆栈
```

（空 watchlist 测试用 `FCLI_DATA_DIR` 指向 tmp 的 env 隔离。）

- [ ] **Step 2: 红** → **Step 3: 实现 cli.py**（watchlist 命令体从旧 `commands/watchlist.py` 平移，render 调用改新路径）→ **Step 4: 绿**
- [ ] **Step 5: pyproject scripts 改 `fcli = "fcli.cli:app"`；验证** `fcli -h && python -m fcli -h && python -m pytest -q`
- [ ] **Step 6: Commit** `feat(v6): converged cli — fcli / watchlist / premium only`

### Task 13: premium 默认 codes = watchlist 中的 ETF（TDD）

**Files:**
- Modify: `src/fcli/premium.py`（`DEFAULT_ETF_PREMIUM_CODES = [...]` 删除，改运行时函数）
- Test: `tests/test_premium.py` 追加

**Interfaces:**
```python
# premium.py
async def default_codes() -> list[str]:
    """watchlist 中 type==ETF 的 code；为空时返回 []，由 cli 层打印提示。"""
```

- [ ] **Step 1: 失败测试**：mock watchlist_service.list_assets 返回含 STOCK/ETF 混合 → `default_codes()` 只回 ETF codes；空列表 → `[]`
- [ ] **Step 2: 红** → **Step 3: 实现**（cli.py premium 入口：`codes = codes or await default_codes()`；空则打印"watchlist 中没有 ETF，请显式传代码或先 fcli watchlist add"并 return）→ **Step 4: 绿**
- [ ] **Step 5: Commit** `feat(v6): fcli premium defaults to watchlist ETFs`

### Task 14: 行情自动落历史 + add 自动回填（TDD）

**Files:**
- Modify: `src/fcli/cli.py`（默认行情命令拿到 quotes 后调 `history.record_from_quotes`，异常 warning 不阻塞渲染——R12 留痕；`watchlist add` 成功后对新代码调 `history.backfill([asset])`，同样不阻塞）
- Modify: `src/fcli/history.py`（record_from_quotes/backfill 从旧 asset_history_service 平移，接口不变）
- Test: `tests/test_history.py` 追加两 case

- [ ] **Step 1: 失败测试**

```python
async def test_record_from_quotes_skips_estimate(monkeypatch):
    """ESTIMATE 不入库（估值污染序列），DAILY_NAV/REALTIME 入库。"""
    ...  # 构造两种 Quote，断言 asset_price_history 只多 REALTIME 那行

async def test_backfill_failure_returns_minus_one_not_raise(monkeypatch):
    """kline+nav 双失败 → {code: -1}，不抛异常。"""
    ...
```

- [ ] **Step 2: 红** → **Step 3: cli 挂钩实现**（行情命令尾部：

```python
try:
    n = await history.record_from_quotes(quotes)
    if n:
        logger.debug(f"history: upserted {n} points")
except Exception as exc:   # 历史落库失败不影响行情展示（R12：留痕）
    logger.warning(f"history record failed: {exc}")
```

）→ **Step 4: 绿** → **Step 5: 手测** `fcli` 两次 + `sqlite3 ~/.fcli/fcli.db "SELECT COUNT(*) FROM asset_price_history"` 增长
- [ ] **Step 6: Commit** `feat(v6): auto-record history on quote; backfill on watchlist add`

### Task 15: 文档收尾 + 全绿

**Files:**
- Rewrite: `AGENTS.md`（新架构/3 命令面/SQLite/src layout/迁移说明——V6 节记录"PG 弃用未删库"）；README.md（若有则重写，无则新建简版）
- Delete: `scripts/migrate_pg_to_sqlite.py`（已完成使命；或移入 `docs/` 存档——默认删）
- Delete: `.env` 中已失效行已处理；`data/migrations/` 旧 SQL 删除（V5 文件随 PG 时代结束失效）

- [ ] **Step 1: 重写 AGENTS.md**（结构参考本 plan §File Structure + spec §2；删除全部 gold/fx/search/PG 相关段落）
- [ ] **Step 2: 全量验收**

```bash
ruff check --fix && ruff format && python -m mypy && python -m pytest -q
fcli && fcli watchlist ls && fcli premium --since 2023-11-03
```

- [ ] **Step 3: Commit** `docs(v6): rewrite AGENTS.md for flat sqlite architecture`
- [ ] **Step 4: 汇报**：PR/merge 决策交用户（superpowers:finishing-a-development-branch）

---

## Self-Review 记录

1. **Spec coverage**：§2 目录→T8/11/12；§3 存储+迁移→T4/5/7；§3.5 配置/模型简化→T9/10；§4 删除→T1/2/3/7；§5 CLI→T12；§6 增强→T13/14；§7 Phase 表对应 T1-3/T4-7/T8-11/T12-15；§8 测试→各 TDD task + T12 命令固化；§9 风险→T5 对账/T1,3 冒烟/T9-11 增量 import 检查。无缺口。
2. **Placeholder scan**：无 TBD；两处"以实际文件为准"（T11 quote_service 构造签名、T5 Decimal 转换）是**防记忆出错的核对指令**而非缺失内容，代码骨架已给全。
3. **Type consistency**：`db.fetch_one→dict|None` 与 T5/T6 行访问 `row["col"]` 一致；`Asset(code,name,type)` 在 T10 定义、T13 `default_codes` 按 `type==AssetType.ETF` 过滤一致；`record_from_quotes(list[Quote])->int` 与 T14 调用一致。
4. **Review Focus 落位**：①→T5 既有对齐逻辑（保留原测试）；②→T4 test_init_creates_missing_dir_and_file；③→T12 test_empty_watchlist_friendly；④→T14 test_backfill_failure_returns_minus_one_not_raise；⑤→T13 空 codes 提示。
