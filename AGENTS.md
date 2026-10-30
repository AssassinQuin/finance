# AI Agent Development Guide

## Project Overview

FCLI is a command-line financial data tool built with Python, async/await patterns, and PostgreSQL with flat table architecture (V4).

**Infrastructure**: Database (PostgreSQL, auto-lazy-init) | FileCache | FileStorage | HttpClient | Interfaces

**Version**: v0.2.0

## Architecture

### Database Schema (V4)

Simple flat tables — no JOINs, no dimension tables, no star schema.

**Data Tables (V5, 2026-10-30 重建):**

| Table                  | Description                                                               |
| ---------------------- | ------------------------------------------------------------------------- |
| `assets`              | 资产主数据 (code, market, asset_type 三元 PK + name, extra JSONB, source)；吸收原 funds + asset_master，基金细分在 extra.fund_type |
| `gold_reserves`       | Central bank gold reserves (country_code, report_date PK, gold_tonnes)；country_name 由 GOLD_COUNTRY_CODES 映射不落库 |
| `gold_supply_demand`  | Gold supply/demand quarterly data (year, quarter PK, 12 metrics)；派生列不落库 |
| `etf_premium_history` | ETF daily close/NAV premium-discount records (etf_code, trade_date PK, rate) |

User watchlist 走 JSON 文件 (`~/.fcli/watchlist.json`)，无 DB 表。汇率不落库（FileCache）。
⚠️ 同库有其他项目（novels/chapters 等 11 张表）：任何 DROP 必须显式列名，禁止 DROP SCHEMA。

### SQL Queries

All queries are simple single-table SELECTs:

```sql
-- Get latest gold reserves
SELECT * FROM gold_reserves
ORDER BY report_date DESC, gold_tonnes DESC;

-- Get exchange rate
SELECT * FROM fx_rates
WHERE base_currency = $1 AND quote_currency = $2;
```

### Datetime Handling

- PostgreSQL TIMESTAMP fields use `datetime` objects
- NOT Unix timestamps
- Use `datetime.now(timezone.utc)` for current time

### Code Mapping

The `code_mapper` module (`fcli/core/code_mapper.py`) provides unified code conversion:

```python
from fcli.core.code_mapper import code_mapper

# Convert code to API-specific format
secid = code_mapper.to_eastmoney_secid(code, market)

# Infer market from code
market = code_mapper.infer_market(code)

# Infer asset type from code
asset_type = code_mapper.infer_type(code)
```

All code↔api_code/secid conversions are handled in one place, avoiding scattered mapping logic.

### Quote Source Architecture (V5.1)

行情源走「能力声明 + 注册表 + 通用路由」（spec: `docs/superpowers/specs/2026-10-30-quote-source-registry-design.md`）：

```python
# 每个源声明 supports(asset) + validate(quote) + data_kinds
# SourceRegistry 按配置 quote_priority（默认 eastmoney→sina→etf88→fund_nav）过滤 supports 得候选链
# QuoteService 纯编排：缓存 → 候选链 → 逐源 fetch → validate → 落链；schema 连续失败≥3 次 error 告警
# Quote.data_kind: realtime / estimate（盘中估算）/ daily_nav（日净值）
```

新增源 = 1 个 QuoteSourceABC 子类 + container 注册 1 行 + `quote_priority` 插 1 个名字。

## CLI Commands

### Command Structure

The CLI uses Typer with nested commands. All commands support `-h` as shortcut for `--help`:

```bash
# Global help
python run.py -h
python run.py --help

# Subcommand help
python run.py watchlist -h
python run.py market -h
python run.py gold -h
python run.py fx -h
```

### Watchlist Commands

```bash
# Default = ls (列出代码，与根命令查行情分离)
python run.py watchlist            # = ls
python run.py watchlist ls

# Add/remove multiple assets (space-separated)
python run.py watchlist add 600519 000858 AAPL
python run.py watchlist rm 600519 000858

# Clear
python run.py watchlist clear
```

### Gold Commands

```bash
# Default = reserves (不再附带查 supply)
python run.py gold
python run.py gold -u              # Force update

# Supply/demand
python run.py gold supply

# History trend (新增)
python run.py gold history CHN -m 60
```

**Available Gold Reserves Sources:**
- `WGCScraper` - World Gold Council (primary)
- `RIAScraper` - Russian Central Bank (RIA Novosti)

### FX Commands

```bash
# Default = rate USD (USD 对所有主要货币)
python run.py fx
python run.py fx USD CNY           # 单汇率
python run.py fx EUR               # EUR 对所有

# Explicit list
python run.py fx list EUR
```

**Available Forex Sources:**
- `ExchangeRateSource` - ExchangeRate API (primary)
- `FrankfurterSource` - Frankfurter API (fallback)

### Market Commands

```bash
# Default = 5 只热门指数基金 (沪深300/创业板/纳指/标普/黄金 ETF)
python run.py market

# Fund search
python run.py market search 沪深 300
python run.py market search 510300 -t ETF
python run.py market search 黄金 -n 5

# Fund detail
python run.py market detail 510300

# Update fund data
python run.py market update
python run.py market update -t ETF -f

# Update and persist ETF premium/discount history
python run.py market premium
```

### Watchlist Service

The `WatchlistService` supports batch operations（通过 container 获取，不再有模块级单例）：

```python
from fcli.core.container import container

# Add multiple assets (0 开头歧义代码会自动调用基金接口探针验证类型)
count = await container.watchlist_service.add_assets(["600519", "000858", "AAPL"])

# Remove multiple assets
count = await container.watchlist_service.remove_assets(["600519", "000858"])

# List all assets
assets = await container.watchlist_service.list_assets()
```

## Database Operations

```python
# CORRECT: command 层用 container.session() 上下文管理器
async def command_handler():
    async with container.session():
        # 通过 container 访问 service；service 内部通过注入的 store 访问 DB
        data = await container.gold_reserve_service.fetch_all_with_auto_update()

# CORRECT: 直接走 store（用于 script 或测试）
async def simple_query():
    store = GoldReserveStore()
    rows = await store._fetch_all("SELECT * FROM gold_reserves")

# INCORRECT: service 层直接调 Database
async def service_method():
    row = await Database.fetch_one(...)  # 不要这样，通过 store

# INCORRECT: Creating Database instances
db = Database()  # Never do this
```

### Store Classes

All Store classes follow the same pattern:

- 继承 `BaseStore[T]`，由 container 在 `xxx_service` property 里实例化并注入到 service 构造函数
- 通过 `_fetch_one` / `_fetch_all` / `_execute` / `_execute_many` 调用 `Database.*`（这些 helper 会先检查 `is_enabled` 并在 DB 不可用时记录 warning）
- service 层不再直接调用 `Database.*`；查询 `DB 是否可用` 用 `store.is_enabled`
- Single-table queries (no JOINs)

**Available Stores:**

- `AssetsStore` - Flat table `assets`（资产主数据 + 模糊搜索 + 基金读取，吸收原 FundStore/AssetMasterStore）
- `GoldReserveStore` - Flat table `gold_reserves`
- `GoldSupplyDemandStore` - Flat table `gold_supply_demand`
- `ETFPremiumStore` - Flat table `etf_premium_history`

## DI Container

The `Container` class (`fcli/core/container.py`) manages all service dependencies:

```python
from fcli.core.container import container

# Access services (lazy-initialized singletons)
service = container.quote_service
service = container.gold_reserve_service

# In command handlers, use container.session()
async with container.session():
    result = await container.quote_service.fetch_all(assets)
```

- All services are lazy-initialized on first access
- Store 实例在 service property 里 `Store()` 构造并注入（不再有模块级单例）
- Services can be replaced for testing
- Module-level singleton: `container = Container()`

## Migration Notes

### V2 → V3 Migration

- Dropped all `dim_*` dimension tables (dim_country, dim_currency, dim_data_source, dim_asset, dim_period, dim_metric)
- Dropped all `fact_*` fact tables (fact_gold_reserve, fact_gpr, fact_fx_rate, fact_quote, fact_gold_supply_demand)
- Renamed `dim_fund` → `funds`, `fact_fund_scale` → `fund_scales`
- Created flat tables: gold_reserves, gpr_history, quotes, fx_rates, gold_supply_demand
- Data migrated via INSERT...SELECT from V2 star schema
- All Stores rewritten: no JOINs, no get_or_create, batch writes via execute_many()

### V3 → V4 Migration

- Dropped 3 unused tables: `quotes`, `fund_scales`, `cache_entries`
- Deleted `QuoteStore` entirely (quotes never read from DB)
- Simplified cache: removed `PostgresCache` + `HybridCache`, kept `FileCache`
- Simplified storage: removed `PostgresStorage` + `HybridStorage`, kept `FileStorage`
- All stores extend `BaseStore[T]` generic base class
- watchlist_assets: `code` as PK, `extra` changed to JSONB
- funds: moved `fund_name_short`, `tracking_index`, `inception_date`, `listing_date` to `extra` JSONB
- Migration scripts: `data/migrations/20260501_01_phase2_table_simplify.sql`

### V4 → Current (2026-06 重构)

- 删除 `watchlist_assets` 表（死代码：写了 CRUD 但 service/command 从未接通），watchlist 统一走 JSON (`~/.fcli/watchlist.json`)
- 删除 `WatchlistAssetStore`、`WatchlistAssetDB`、模块底部 5 个 store 单例（fund/gold/gpr/gold_supply_demand/exchange_rate）
- Store 层改为 container 注入：`Container.xxx_service` property 内 `Store()` 实例化并传给 service 构造函数
- service 层不再直接调 `Database.*`：`Database.is_enabled()` → `store.is_enabled`，`Database.fetch_one(...)` → 新增 store 方法（如 `FundStore.get_last_update_time()`）
- `BaseStore` 新增 `is_enabled` property；`_fetch_*` / `_execute*` 在 DB 不可用时记录 warning（R12 显性化）
- `DataSourceABC.is_available()` 删除（接口 + 5 实现，全仓库零调用）
- `AkShareScraper` sync 阻塞 → `asyncio.to_thread`；`GPRScraper._download_excel` 改用 `HttpClient.get_binary(timeout=120)`
- 已删除历史 V3 迁移脚本，避免误运行破坏当前 schema
- 修复 10 个失败测试（pytest-asyncio session loop scope + SQL `make_interval` + 接口对齐）
- 新增 `code_mapper` 单测（48 cases）和 `watchlist_service` 基金探针测试（8 cases）

### Current (2026-10-30 精简)

- CLI 收敛为 4 组命令：watchlist / market / gold / fx（`test_main_cli.py` 固化断言）
- 删除 gpr / fcpi 两条命令链（commands/service/store/scraper/model/presenter/config/conftest/测试）
- search / data 命令组保持未注册状态但代码保留：`market search` 与 `watchlist add <名称>` 的运行时依赖（asset_search_service → assets + eastmoney suggest），refresh-master 是 assets 唯一全量刷新入口
- pyproject.toml 补回 `[tool.mypy]` 段头（此前误挂在 setuptools 段下）

### V5 Schema Rebuild (2026-10-30)

- 8 表 → 4 表（migration: `data/migrations/20261030_01_schema_v5_rebuild.sql`，数据全部弃置重建）
- `funds` + `asset_master` 合并为 `assets`（三元 PK，基金细分进 extra.fund_type，消灭 mirror_funds 镜像同步）；Fund/FundSearchResult 模型删除，仅留 FundType/InvestType 枚举
- `gold_reserves` 去 country_name/data_source/fetched_at/id（name 由 `models/gold.py GOLD_COUNTRY_CODES` 映射）；`gold_supply_demand` 去 id/data_source/supply_demand_balance/price_avg_usd（write-only 列）
- 删除死表 `fx_rates`（write-only，读走 FileCache）+ ExchangeRateStore；`etf_premium_history` 去 etf_name 冗余列（展示用抓取时内存数据）
- 修复隐藏 bug：fund_scraper 的 tracking_index/name_short/is_active 顶层 kwarg 被 pydantic 静默丢弃从未落库 → 改传 extra dict
- 基金月度刷新判断改 `MAX(updated_at) WHERE asset_type='FUND' AND source='fund-update'`（防 suggest 回写污染）
- 删除全部旧 migration SQL，migrations/ 只留 V5 一个文件

### V1 → V2 → V3 → V4 → Current History

- V1: Simple tables (gold_reserves, gpr_history)
- V2: Star schema (dim*\* + fact*\*) — over-engineered for a CLI tool
- V3: Flat tables — simple, no JOINs, same PG benefits
- V4: Simplified flat tables — dropped unused tables, simplified cache/storage
- Current: V5 schema 重建（4 表：assets / gold_reserves / gold_supply_demand / etf_premium_history）+ gpr/fcpi 链删除

## Testing

All commands tested and working:

```bash
python run.py -h              # Show help
python run.py watchlist -h    # Watchlist help
python run.py market -h       # Market help
python run.py gold -h         # Gold help
python run.py fx -h           # FX help
```

## File Structure

```
fcli/
├── main.py              # CLI entry (Typer)
├── commands/            # CLI command handlers
│   ├── watchlist.py     # Watchlist commands (add/rm/ls/clear)
│   ├── market.py        # Market commands (search/detail/update/premium)
│   ├── gold.py          # Gold commands (reserves/supply/history)
│   ├── fx.py            # FX commands (rate/list)
│   ├── search.py        # 统一资产搜索（未注册顶层命令；market search 复用其 _search）
│   └── data.py          # 数据维护（未注册顶层命令；refresh-master 是 asset_master 刷新入口）
├── core/
│   ├── cache.py         # FileCache (file-based cache)
│   ├── cache_strategy.py # AssetType-based cache strategy
│   ├── config.py        # Settings + config singleton
│   ├── container.py     # DI container (lazy singletons + Store injection)
│   ├── database.py      # PostgreSQL pool (auto-lazy-init)
│   ├── exceptions.py    # Custom exceptions
│   ├── code_mapper.py   # Unified code mapping (code↔api_code/secid conversions)
│   ├── storage.py       # FileStorage (JSON local)
│   ├── interfaces/      # Interface definitions (Protocol + ABC)
│   │   ├── cache.py     # CacheABC
│   │   ├── source.py    # QuoteSourceABC
│   │   └── storage.py   # StorageABC
│   ├── models/          # Pydantic v2 models
│   │   ├── asset.py     # Asset, AssetType, Market
│   │   ├── asset_master.py # AssetMaster（assets 表模型）
│   │   ├── base.py      # AssetType, Market, ScraperResult[T]
│   │   ├── etf_premium.py  # ETFPremiumHistory
│   │   ├── fund.py      # FundType, InvestType 枚举（基金细分存 AssetMaster.extra）
│   │   ├── gold.py      # GoldReserve + GOLD_COUNTRY_CODES 映射
│   │   └── gold_supply_demand.py
│   └── stores/          # Data access layer (flat tables)
│       ├── base.py            # BaseStore[T] 基类（封装 _fetch/_execute + is_enabled）
│       ├── asset.py           # AssetsStore（assets 主数据 + 搜索 + 基金读取）
│       ├── etf_premium.py     # ETFPremiumStore（etf_premium_history）
│       ├── gold.py            # GoldReserveStore
│       └── gold_supply_demand.py # GoldSupplyDemandStore
├── services/
│   ├── asset_search_service.py # 资产搜索（asset_master + eastmoney suggest）
│   ├── etf_premium_service.py  # ETF 折溢价
│   ├── quote_registry.py       # SourceRegistry（源能力声明 + 优先序候选链）
│   ├── quote_service.py       # Quote 编排器（缓存→候选链→validate→落链）
│   ├── gold_reserve_service.py
│   ├── gold_supply_demand_service.py
│   ├── forex_service.py       # Forex service
│   ├── fund_service.py        # Fund service
│   ├── watchlist_service.py   # Watchlist service (batch ops)
│   └── scrapers/        # Data scrapers
│       ├── base.py            # BaseScraper[T], ScraperResult[T]
│       ├── akshare_scraper.py # A-stock (Akshare)
│       ├── eastmoney_suggest_source.py # 东财搜索建议（asset search 用）
│       ├── etf88_estimate_source.py # 易天富盘中估算估值（ESTIMATE，非官方）
│       ├── etf_premium_scraper.py # ETF 折溢价抓取
│       ├── fund_scraper.py    # Fund data (Akshare)
│       ├── fund_nav_quote_source.py # Fund NAV quote source
│       ├── sina_quote_source.py # Sina quote source
│       ├── eastmoney_quote_source.py # Eastmoney quote source
│       ├── imf_scraper.py     # IMF data
│       ├── wgc_scraper.py     # WGC gold reserves
│       ├── ria_scraper.py     # RIA (Russian Central Bank) gold reserves
│       ├── exchangerate_source.py # ExchangeRate API forex source
│       └── frankfurter_source.py # Frankfurter API forex source
├── infra/
│   └── http_client.py   # HTTP client wrapper (aiohttp)
└── utils/
    ├── base_presenter.py  # Presenter 基类
    ├── asset_presenter.py # 资产搜索结果渲染
    ├── fund_presenter.py  # Fund/Forex rendering
    ├── gold_presenter.py  # Gold rendering
    ├── quote_presenter.py # Quote rendering
    ├── presenter.py     # ConsolePresenter 组合 (Rich)
    ├── calc.py          # 计算工具
    ├── command.py       # 命令共享工具
    ├── currency.py      # 货币工具
    ├── logger.py        # Logging
    └── time_util.py     # Time utilities
```

## Common Tasks

### Adding New Data Source

1. Create scraper in `fcli/services/scrapers/`
2. Create Store class in `fcli/core/stores/` (single flat table, no JOINs)
3. Add command in `fcli/commands/`

* [ ] Modifying Existing Data

1. Update table schema (ALTER TABLE or recreate)
2. Update Store class queries
3. Update Pydantic model in `fcli/core/models/`
4. Test with `python run.py <command>`

## Performance Optimization

- [ ] Proper indexes on flat tables
- [ ] Connection pooling via asyncpg
- [ ] `execute_many()` for batch writes

## Error Handling

- Database unavailable → fallback to file cache
- Scraper failure → log and continue
- Invalid data → skip with warning

## Security

- Environment variables for credentials (`.env`)
- No hardcoded passwords
- SQL injection prevention via parameterized queries

## Code Quality

- 所有文件修改后必须运行 ruff 检查并修复格式问题：`ruff check --fix && ruff format`
