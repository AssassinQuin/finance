# FCLI V6 重构设计（Rebuild）

**日期**: 2026-11-03
**分支**: `rebuild-v6`
**状态**: 已确认（用户 2026-11-03 批准）

## 1. 背景与目标

FCLI 当前 ~60 文件、5 层目录、PG 依赖，功能冗余（gold/fx/search/fund 链均已非核心需求）。
本次重构为**删除性重建**：只保留最新需求的最小集合，按 Python 标准布局（src layout）重排，存储迁 SQLite，彻底脱离 PG。

### 保留的核心需求

1. `fcli` 一条命令查看关注列表（基金/指数/ETF）实时行情（现 9 维表，含溢价列）
2. `watchlist add/rm/ls/clear` 持仓管理；**自动**积累价格/净值历史（查询时顺手 upsert，add 时自动回填）
3. `fcli premium` 溢价历史 + 今年/3年百分位

### 非目标（明确不做）

- 买卖建议/信号功能（用户明确：先不要）
- MCP server（未来可加，本次不做）
- gold / fx / market search / market detail / market update / assets 主数据维护
- 名称搜索式 `watchlist add`（随 assets 表删除，add 只接受代码）

## 2. 新目录结构（src layout，平铺优先）

```
finance/
├── src/fcli/
│   ├── __init__.py          # __all__ 显式公开接口 + __version__
│   ├── __main__.py          # python -m fcli
│   ├── cli.py               # Typer 入口：3 个命令（fcli / watchlist / premium）
│   ├── config.py            # Settings：删 FCLI_DB__* 5 项，+ db_path（默认 ~/.fcli/fcli.db）
│   ├── db.py                # aiosqlite：连接管理 + 2 表 DDL + fetch_one/fetch_all/execute/execute_many
│   ├── http.py              # HttpClient（aiohttp 封装）
│   ├── cache.py             # FileCache + AssetType 缓存策略（吸收 cache_strategy.py）
│   ├── logger.py            # RichHandler 日志
│   ├── exceptions.py        # 精简后的自定义异常
│   ├── codemap.py           # code↔market/asset_type/secid 映射（48 测试护住）
│   ├── models.py            # 合并剩余 pydantic 模型：Asset/Market/AssetType/Quote/DataKind/
│   │                        #   ETFPremiumHistory/AssetPricePoint
│   ├── quotes.py            # 源注册表 + 编排（缓存→候选链→validate）+ QuoteSource Protocol
│   ├── sources/             # 唯一子包（4 个行情源，真子域）
│   │   ├── __init__.py      # __all__ 导出 4 源
│   │   ├── eastmoney.py
│   │   ├── sina.py
│   │   ├── etf88.py
│   │   └── fund_nav.py      # pingzhongdata 净值源（净值历史 + 溢价共用）
│   ├── kline.py             # 日 K 双源（东财主/腾讯回退，不复权收盘价）
│   ├── premium.py           # 溢价抓取+净值对齐+百分位（吸收 ETFPremiumService/Store/Scraper）
│   ├── history.py           # 价格/净值历史自动累积 + add 时回填（吸收 AssetHistoryService/Store）
│   ├── watchlist.py         # 持仓 service（JSON 文件 ~/.fcli/watchlist.json）
│   └── render.py            # Rich 表格渲染（合并 5 个 presenter + command.py 的 run_command）
├── tests/                   # 平行测试目录（镜像 src 结构）
│   ├── conftest.py          # SQLite :memory: fixture（替代 PG fixture）
│   ├── test_cli.py          # 命令注册断言（固化 3 命令面）
│   ├── test_codemap.py      # 原有 48 cases 迁移
│   ├── test_quotes.py       # registry/编排逻辑
│   ├── test_premium.py      # 对齐+百分位逻辑
│   ├── test_history.py      # upsert/回填逻辑
│   └── test_watchlist.py    # 原有 8 cases 迁移
├── scripts/
│   └── migrate_pg_to_sqlite.py   # 一次性数据搬迁（跑完可删）
└── pyproject.toml           # [project.scripts] fcli = "fcli.cli:main"
```

### 关键架构决策

| 决策 | 理由 |
|---|---|
| 删 DI 容器（container.py） | 13 文件不需要懒加载单例容器；模块级直接组合 |
| 删 BaseStore/Store 类层次 | 只剩 2 张表，SQL 直接写在 premium.py/history.py |
| 删 `is_enabled`/PG 降级逻辑 | SQLite 本地文件不存在"服务不可用"，缺库自动建 |
| 删 interfaces/（ABC 层） | 4 个源用 quotes.py 内轻量 Protocol 替代 |
| SQL 占位符直接写 `?` | 不做方言翻译层（剩余 SQL 量小，直改最干净） |
| 保留 WAL 模式 | CLI 高频短写，WAL 避免锁冲突 |

## 3. 存储（SQLite）

- 路径：`~/.fcli/fcli.db`（config 可覆盖）
- 2 张表，PK 结构不变：

```sql
-- 列结构逐字对齐 PG 现表（实测 2026-11-03）
CREATE TABLE IF NOT EXISTS etf_premium_history (
    etf_code     TEXT NOT NULL,
    trade_date   TEXT NOT NULL,   -- ISO 日期；PG 为 date，SQLite 存 TEXT，读取时 fromisoformat
    close_price  REAL NOT NULL,
    nav          REAL NOT NULL,
    premium_rate REAL NOT NULL,
    fetched_at   TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (etf_code, trade_date)
);
-- 注：PG 现表无 etf_name 列（V5 已去冗余，名称仅存内存模型用于展示）
CREATE TABLE IF NOT EXISTS asset_price_history (
    code       TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    price      REAL NOT NULL,
    data_kind  TEXT NOT NULL,
    source     TEXT NOT NULL,
    PRIMARY KEY (code, trade_date)
);
```

- 数据迁移：`scripts/migrate_pg_to_sqlite.py` 读 PG 两表 → 写 SQLite（premium ~2900 行 + price history），跑完即弃
- **PG 库不动**（novels 等其他项目共用，仅 fcli 弃用；不执行任何 DROP）

## 3.5 数据结构简化（2026-11-03 用户授权追加："可以重构数据结构"）

| 现状（冗余） | 重构后 |
|---|---|
| Settings 含 10 个嵌套配置类（db/cache/trading_hours/proxy/api/gold/datasource×6子类/http/display） | **单类平铺 ~10 字段**：log_level / data_dir / db_path / cache TTL 若干 / http_timeout / proxy / display 开关 |
| 数据源 URL 放配置类 | URL 作为**源文件内常量**（单用户工具，改源直接改代码） |
| models 包 7 文件；Asset 含 code/api_code/name/market/type 等 | 单 `models.py`；**Asset 瘦身为 code/name/type**（market 由 codemap.infer_market 即时推导，不落字段） |
| Quote 15+ 字段 + extra dict | 精简为 code/name/price/change_percent/update_time/type/data_kind/source |
| QuoteSourceABC（abstract 基类 + 注册容器） | `typing.Protocol`（quotes.py 内定义，4 源结构性实现） |
| watchlist.json 含 market 字段 | 新写入不含；**读取容忍旧字段**（extra="ignore"），旧文件无需迁移 |

表结构维持 §3 不再进一步动（已是最小平表，列与 PG 逐字对齐）。

## 4. 删除清单（文件级）

**命令**: `commands/{gold,fx,search,data,market,watchlist}.py` + `main.py`（market premium 逻辑并入 cli.py）
**服务**: `services/{gold_reserve_service,gold_supply_demand_service,forex_service,fund_service,asset_search_service,quote_service,quote_registry,etf_premium_service,watchlist_service}`（后四者逻辑分别并入 quotes/premium/watchlist）
**抓取**: `scrapers/{wgc,ria,imf,akshare,fund,eastmoney_suggest,etf_premium_scraper,fund_nav_quote_source,sina,eastmoney_quote,etf88_estimate}_scraper|source`（保留逻辑迁入 sources/ 与 kline.py）
**存储**: `stores/{base,asset,gold,gold_supply_demand,etf_premium,asset_price_history}.py`
**模型**: `models/{asset_master,gold,gold_supply_demand,fund,base,asset,etf_premium}.py` → 合并 models.py
**基建**: `core/{container,database}.py`、`core/interfaces/`、`utils/{presenter,gold_presenter,fund_presenter,asset_presenter,quote_presenter,currency,command,calc,time_util,base_presenter}.py`
**配置**: `.env` 的 `FCLI_DB__{HOST,PORT,USER,PASSWORD,DATABASE}` 删除
**依赖**: 删 `asyncpg`、`akshare`（及仅其使用的传递依赖）；加 `aiosqlite`
**数据库表**: gold_reserves / gold_supply_demand / assets 数据弃置（迁移脚本不搬）

## 5. CLI 面（重构后全部命令）

```bash
fcli                              # 关注列表行情表（含溢价列，9 维信息）
fcli watchlist add 513100 159612  # 纯代码；新代码自动回填历史
fcli watchlist rm 513100 / ls / clear
fcli premium [codes] [--since YYYY-MM-DD]  # 默认 = watchlist 中的 ETF（不再 hardcode 159659/159612）
```

兼容入口：`python -m fcli`；删除 `python run.py`。

## 6. 行为增强（需求 2）

1. 行情查询后顺手 upsert 当日 price/NAV → `asset_price_history`
2. `watchlist add <新代码>` 时自动回填该资产历史（原 backfill 逻辑移入 history.py）

## 7. 实施阶段（每 Phase 结束 pytest 全绿 + git commit）

| Phase | 内容 | 验证 |
|---|---|---|
| 0 | 分支 `rebuild-v6` + 本 spec 提交 | ✅ 已完成 |
| 1 | 删除全部非保留链 + 依赖 + 对应测试；旧结构内先跑绿 | pytest（剩余测试）+ `python run.py watchlist -h` |
| 2 | `db.py`（aiosqlite）落地；剩余 SQL 改 `?`；数据迁移脚本跑通 | premium 表行数对账 PG=SQLite |
| 3 | src layout 重排 + 删 container + import 全改 + `fcli` 入口 + pyproject scripts | `fcli -h` / `python -m fcli` / pytest |
| 4 | 行为增强（premium 默认 watchlist / 自动 upsert / add 回填）+ AGENTS.md + README 重写 | 全命令手测 + pytest + ruff + mypy |

## 8. 测试策略

- 单元：codemap（48）、watchlist 探针（8）、premium 对齐/百分位、history upsert、quotes 编排（mock 源）
- 集成：SQLite `:memory:` fixture 建 DDL 直接测 SQL
- 命令面固化：test_cli.py 断言仅 3 个命令注册（防功能蠕变回归）
- 不测：外部接口真实响应（原有原则保持）

## 9. 风险与对策

| 风险 | 对策 |
|---|---|
| 数据迁移丢行 | 脚本内置行数对账 + PK 抽样比对，不一致即失败退出 |
| 删链遗漏导致 import 残骸 | Phase 1/3 每步 `ruff check` + `python -c "import fcli"` 冒烟 |
| 用户肌肉记忆 `python run.py` | README 首行注明 `fcli` 新入口；可后续按需补 2 行 shim |
| 东财限流（K线/净值） | 保持现有腾讯回退与重试逻辑原样迁移 |
