# FCLI - 命令行金融行情工具

FCLI 是一个基于 Python 的轻量级命令行金融工具，支持 A股、港股、美股、公募基金、汇率及黄金储备等数据的实时查询。

**版本**: v0.2.0

## 核心特性

- **智能黄金追踪**: 跟踪全球前20大央行黄金储备，显示 1月/3月/6月/12月变化趋势
- **多数据源支持**: Akshare (A股/基金)、东方财富、ExchangeRate API、Frankfurter API、IMF、WGC、RIA (俄罗斯央行)等数据源
- **统一代码映射**: 通过 `code_mapper` 模块统一处理不同市场的代码转换逻辑
- **高性能并发**: 基于 `asyncio` 异步抓取，支持并发请求
- **文件缓存**: FileCache 文件缓存，支持动态 TTL
- **灵活存储**: PostgreSQL (Docker) + 本地 JSON 文件降级
- **模块化架构**: 清晰的分层设计，DI 容器模式，易于维护和扩展

## 快速开始

```bash
# 查看帮助 (支持 -h 简写)
python run.py -h
python run.py --help

# 查询自选股行情 (默认命令)
python run.py
python run.py 600519 000001 AAPL
```

## 命令详解

### 自选管理 (watchlist)

```bash
# 默认 = ls
python run.py watchlist            # = ls
python run.py watchlist ls

# 添加/删除（位置参数，空格分隔多个）
python run.py watchlist add 600519
python run.py watchlist add 600519 000858 AAPL
python run.py watchlist rm 600519 000858

# 清空
python run.py watchlist clear
```

### 黄金数据 (gold)

```bash
# 默认 = reserves（不再附带查 supply）
python run.py gold
python run.py gold -u              # 强制更新

# 供需数据
python run.py gold supply

# 储备历史趋势（新增）
python run.py gold history             # 默认 USA 60 月
python run.py gold history CHN         # 中国
python run.py gold history CHN -m 120  # 中国 120 月
```

### 地缘政治风险指数 (gpr)

```bash
# 默认 = index（只显示分析报告，不画图）
python run.py gpr                   # 全球 GPR
python run.py gpr CHN               # 中国（位置参数）
python run.py gpr -t GPRT           # GPR 威胁指数
python run.py gpr USA -t GPRA       # 美国 GPR 行为指数
python run.py gpr -u                # 强制更新
python run.py gpr -u -f             # 全量更新（含 44 国数据）

# 历史趋势图
python run.py gpr history
python run.py gpr history CHN -m 60

# 多国对比（空格分隔，不再用逗号）
python run.py gpr compare CHN USA RUS
```

### 金融危机压力指数 (fcpi)

5 维合成 0-100 分 + 红黄绿灯，追踪全球金融危机压力（BIS AI 泡沫 + 对冲基金杠杆 + 中美利差等）。设计依据 BIS AER 2026 + Fed FEDS Notes。

```bash
# 默认 = 计算当前 FCPI + 报告
python run.py fcpi
python run.py fcpi --override basis_trade=900   # 覆盖基差交易规模($B)
python run.py fcpi -o move=115 -o vix=28        # 多指标覆盖

# 存历史快照（每日 upsert，需 DB）
python run.py fcpi --save

# 历史趋势图（含 40 黄线 / 65 红线）
python run.py fcpi history
python run.py fcpi history -m 12
```

**自动抓取 `[live]`**（需配 `FRED_API_KEY`）：美10Y / VIX / HY利差 / 期限溢价 / 美元指数 (FRED) + 中国10Y (akshare) + 中美利差 (推算) + 科创50 PE (中证指数)

**需手动获取 `[默认]`**（用 `--override` 覆盖，下表为权威数据源）：

| override key | 默认 | 真实值来源（去哪查） | 频率 |
|---|---|---|---|
| `basis_trade` | 830 | [Fed FEDS Notes](https://www.federalreserve.gov/econres/feds-notes.htm)（搜 "basis trade"，最新 $830B @ 2025-09） | 季度 |
| `hf_treasury` | 4000 | [Fed FEDS Notes](https://www.federalreserve.gov/econres/feds-notes.htm)（搜 "hedge fund Treasury"，$4.0T） | 季度 |
| `private_credit` | 1500 | [BIS Annual Economic Report](https://www.bis.org/publ/arpdf/ar2026e1.htm) Ch.I | 季度 |
| `move` | 100 | ICE MOVE（付费）/ 新闻引用（搜 "MOVE index current"） | 月度 |

> 当前默认值（830/4000/1500）经 Fed FEDS Notes 2026-06-22 + BIS AER 2026 原文核实（T0）。约 2026-09 Fed 下次更新时复查。

### 基金市场 (market)

```bash
# 默认 = 显示 5 只热门指数基金
python run.py market

# 搜索基金
python run.py market search 沪深 300
python run.py market search 510300 -t ETF
python run.py market search 黄金 -n 5

# 查看基金详情
python run.py market detail 510300

# 更新基金数据
python run.py market update
python run.py market update -t ETF -f

# 更新并保存 ETF 折溢价历史（默认 159659 纳指100ETF + 159612 标普500ETF）
python run.py market premium
python run.py market premium 159659 159612 --since 2026-01-01
```

### 汇率查询 (fx)

```bash
# 默认 = USD 对所有主要货币
python run.py fx
python run.py fx USD CNY            # USD/CNY 单汇率
python run.py fx EUR                # EUR 对所有主要货币

# 显式 list（等价于 fcli fx）
python run.py fx list
python run.py fx list EUR
```

## 命令层级

```
fcli                              # 默认 = 查询自选行情
├── watchlist                     # 自选股管理 (默认 = ls)
│   ├── ls                        # 列出自选
│   ├── add <codes...>            # 添加多个自选
│   ├── rm <codes...>             # 删除多个自选
│   └── clear                     # 清空自选
├── market                        # 基金市场 (默认 = 热门基金)
│   ├── search <query>            # 搜索基金
│   ├── detail <code>             # 基金详情
│   ├── update                    # 更新数据
│   └── premium [codes...]        # 更新/保存 ETF 折溢价
├── gold                          # 黄金数据 (默认 = reserves)
│   ├── reserves [-u]             # 央行储备
│   ├── supply [-u]               # 供需数据
│   └── history [country] [-m N]  # 储备历史趋势
├── gpr                           # 地缘政治风险 (默认 = index，不画图)
│   ├── index [country] [-t T]    # 当前分析
│   ├── history [country] [-m N]  # 历史趋势图
│   └── compare <countries...>    # 多国对比 (空格分隔)
└── fx                            # 汇率 (默认 = rate USD)
    ├── rate [base] [quote]       # 单汇率或 base 对所有
    └── list [base]               # base 对所有主要货币
```

**统一规则**：
- 位置参数 = 实体标识（code/country/base）
- Option = 修饰符（`-u`/`-t`/`-m`/`-c`），全部 `--kebab-case`
- 多值用空格分隔（不逗号）
- `-u` 统一表示"强制更新"

## 项目架构

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Entry Point                                                            │
│  run.py → fcli.main:app (Typer CLI)                                    │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  CLI Layer (fcli/commands/)                                             │
│  watchlist | market | gold | gpr | fx                                   │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Service Layer (fcli/services/)                                         │
│  QuoteService | GoldReserveService | GoldSupplyDemandService |          │
│  ForexService | GprService | FundService | WatchlistService             │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  DI Container (fcli/core/container.py)                                  │
│  Container — 懒加载单例，依赖注入，可替换依赖 (测试友好)               │
│  CacheStrategy — 基于 AssetType 的动态 TTL 缓存策略                    │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Data Source Layer (fcli/services/scrapers/)                            │
│  BaseScraper[T] → AkshareScraper | IMFScraper | WGCScraper |           │
│  GprScraper | FundScraper | RIAScraper | SafeScraper                    │
│  QuoteSourceABC → SinaQuoteSource | EastmoneyQuoteSource |              │
│                   FundQuoteSource                                        │
│  ForexSourceABC → ExchangeRateSource | FrankfurterSource                │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Data Access Layer (fcli/core/stores/)                                  │
│  BaseStore[T] → GoldReserveStore | ExchangeRateStore | FundStore |      │
│                GPRHistoryStore | GoldSupplyDemandStore                  │
│  (Store 实例由 Container 注入到 Service 构造函数，无模块级单例)         │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Infrastructure (fcli/core/ + fcli/infra/)                              │
│  Database (PostgreSQL, auto-lazy-init) | FileCache | FileStorage |    │
│  HttpClient | Interfaces (Protocol + ABC)                              │
└─────────────────────────────────────────────────────────────────────────┘
```

### 目录结构

```
fcli/
├── main.py              # CLI 入口 (Typer)
├── commands/            # CLI 命令处理器
│   ├── watchlist.py     # 自选股命令 (add/rm/ls/clear)
│   ├── market.py        # 基金市场命令 (search/detail/update)
│   ├── gold.py          # 黄金命令 (reserves/supply)
│   ├── gpr.py           # GPR 命令 (index/history)
│   └── fx.py            # 汇率命令 (rate)
├── core/
│   ├── cache.py         # 文件缓存 (FileCache)
│   ├── cache_strategy.py # 基于 AssetType 的缓存策略
│   ├── config.py        # 配置管理 (Settings + config 单例)
│   ├── container.py     # DI 容器 (懒加载单例，依赖注入 + Store 注入)
│   ├── database.py      # PostgreSQL 连接池 (auto-lazy-init)
│   ├── exceptions.py    # 自定义异常
│   ├── code_mapper.py   # 统一代码映射 (统一处理 code↔api_code/secid 转换)
│   ├── storage.py       # JSON 本地存储 (FileStorage)
│   ├── interfaces/      # 接口定义 (Protocol + ABC)
│   │   ├── cache.py     # CacheABC
│   │   ├── database.py  # DatabaseABC
│   │   ├── http.py      # HttpClientABC
│   │   ├── source.py    # QuoteSourceABC
│   │   └── storage.py   # StorageABC
│   ├── models/          # Pydantic v2 领域模型
│   │   ├── asset.py     # Asset, AssetType, Market
│   │   ├── base.py      # ScraperResult
│   │   ├── fund.py      # Fund, FundType
│   │   ├── gold.py      # GoldReserve
│   │   ├── gold_supply_demand.py
│   │   └── gpr.py       # GprRecord
│   └── stores/          # 数据访问层 (单表查询，无 JOIN)
│       ├── base.py            # BaseStore[T] 基类 (封装 _fetch / _execute + is_enabled)
│       ├── gold.py            # GoldReserveStore
│       ├── gpr.py             # GPRHistoryStore
│       ├── exchange_rate.py   # ExchangeRateStore
│       ├── gold_supply_demand.py
│       └── fund.py            # FundStore
├── services/
│   ├── quote_service.py       # 行情服务
│   ├── gold_reserve_service.py
│   ├── gold_supply_demand_service.py
│   ├── forex_service.py       # 汇率服务
│   ├── gpr_service.py         # GPR 服务
│   ├── fund_service.py        # 基金服务
│   ├── watchlist_service.py   # 自选股服务 (批量操作)
│   └── scrapers/        # 数据抓取器
│       ├── base.py            # BaseScraper[T], ScraperResult[T]
│       ├── akshare_scraper.py # A股行情 (Akshare)
│       ├── fund_scraper.py    # 基金数据 (Akshare)
│       ├── fund_quote_source.py # 基金行情源
│       ├── sina_quote_source.py # 新浪行情源
│       ├── eastmoney_quote_source.py # 东方财富行情源
│       ├── gpr_scraper.py     # GPR 数据
│       ├── imf_scraper.py     # IMF 数据
│       ├── wgc_scraper.py     # WGC 黄金储备
│       ├── ria_scraper.py     # RIA 俄罗斯央行黄金储备
│       ├── exchangerate_source.py # ExchangeRate API 汇率源
│       ├── frankfurter_source.py # Frankfurter API 汇率源
│       └── safe_scraper.py    # 通用安全抓取器
├── infra/
│   └── http_client.py   # HTTP 客户端封装 (aiohttp)
├── utils/
│   ├── presenter.py     # 终端输出格式化 (Rich)
│   ├── logger.py        # 日志工具
│   └── time_util.py     # 时间工具
└── scripts/
    ├── archive/
    │   └── migrate_v3.py    # V3 迁移 (V2→V3 扁平化，已归档)
    ├── import_wgc_data.py
    └── save_gold_reserves.py
```

## 配置

### 环境变量

```bash
# 复制配置模板
cp .env.example .env
```

```bash
# 数据库配置 (可选)
FCLI__DB__HOST=127.0.0.1
FCLI__DB__PORT=5432
FCLI__DB__USER=postgres
FCLI__DB__PASSWORD=your_password
FCLI__DB__DATABASE=fcli

# FRED API Key（fcpi 命令自动抓取必需，免费申请）
# 申请：https://fredaccount.stlouisfed.org/apikeys.html
FRED_API_KEY=your_fred_api_key
```

### 数据库初始化

```bash
python -m fcli.scripts.migrate migrate

# 或使用 Docker 启动 PostgreSQL
cd /Users/ganjie/skills/dockerfile/postgres && docker compose up -d
```

## 数据库表结构 (V4)

| 表名                 | 说明                                                                  |
| -------------------- | --------------------------------------------------------------------- |
| `gold_reserves`      | 央行黄金储备 (country_code, gold_tonnes, report_date)                 |
| `gpr_history`        | 地缘政治风险指数 (country_code, gpr_index, report_date)               |
| `fx_rates`           | 汇率 (base_currency, quote_currency, rate, fetched_at)                |
| `gold_supply_demand` | 黄金供需 (year, quarter, 供需指标)                                    |
| `funds`              | 基金元数据 (fund_code, fund_name, fund_type, extra JSONB)             |
| `fcpi_history`       | 金融危机压力指数快照 (snapshot_date, total_score, level, dimension_scores) |

自选股 (watchlist) 走 JSON 文件 (`~/.fcli/watchlist.json`)，无 DB 表。

## 技术栈

| 类别        | 技术                                           |
| ----------- | ---------------------------------------------- |
| CLI 框架    | Typer + Rich                                   |
| 异步运行时  | asyncio                                        |
| HTTP 客户端 | aiohttp                                        |
| 数据库      | PostgreSQL (asyncpg)                           |
| 缓存        | File (FileCache)                               |
| 数据抓取    | Akshare, BeautifulSoup                         |
| 数据验证    | Pydantic v2                                    |
| 代码映射    | 统一 code_mapper 模块                           |
| 类型检查    | mypy (strict mode)                             |
| 代码规范    | Ruff                                           |

## 开发

```bash
# 安装依赖
pip install -e .

# 类型检查
mypy fcli

# 代码检查
ruff check fcli

# 运行测试
pytest
```

## License

MIT
