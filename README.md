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
│  watchlist | market | gold | fx                                          │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Service Layer (fcli/services/)                                         │
│  QuoteService | GoldReserveService | GoldSupplyDemandService |          │
│  ForexService | FundService | ETFPremiumService | WatchlistService      │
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
│  FundScraper | RIAScraper | ETFPremiumScraper                            │
│  QuoteSourceABC → SinaQuoteSource | EastmoneyQuoteSource |              │
│                   FundNavQuoteSource                                      │
│  ForexSourceABC → ExchangeRateSource | FrankfurterSource                │
└─────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────┐
│  Data Access Layer (fcli/core/stores/)                                  │
│  BaseStore[T] → AssetsStore | GoldReserveStore |                        │
│                GoldSupplyDemandStore | ETFPremiumStore                  │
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
│   ├── market.py        # 基金市场命令 (search/detail/update/premium)
│   ├── gold.py          # 黄金命令 (reserves/supply/history)
│   ├── fx.py            # 汇率命令 (rate/list)
│   ├── search.py        # 统一资产搜索 (未注册顶层命令，market search 复用)
│   └── data.py          # 数据维护 (未注册顶层命令，refresh-master 刷新 asset_master)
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
│   │   ├── source.py    # QuoteSourceABC
│   │   └── storage.py   # StorageABC
│   ├── models/          # Pydantic v2 领域模型
│   │   ├── asset.py     # Asset, AssetType, Market
│   │   ├── asset_master.py # AssetMaster (assets 表模型)
│   │   ├── base.py      # AssetType, Market, ScraperResult
│   │   ├── etf_premium.py  # ETFPremiumHistory
│   │   ├── fund.py      # FundType, InvestType 枚举
│   │   ├── gold.py      # GoldReserve + GOLD_COUNTRY_CODES
│   │   └── gold_supply_demand.py
│   └── stores/          # 数据访问层 (单表查询，无 JOIN)
│       ├── base.py            # BaseStore[T] 基类 (封装 _fetch / _execute + is_enabled)
│       ├── asset.py           # AssetsStore (assets 主数据 + 搜索)
│       ├── etf_premium.py     # ETFPremiumStore (etf_premium_history)
│       ├── gold.py            # GoldReserveStore
│       └── gold_supply_demand.py
├── services/
│   ├── asset_search_service.py # 资产搜索 (asset_master + 东财 suggest)
│   ├── etf_premium_service.py  # ETF 折溢价
│   ├── quote_service.py       # 行情服务
│   ├── gold_reserve_service.py
│   ├── gold_supply_demand_service.py
│   ├── forex_service.py       # 汇率服务
│   ├── fund_service.py        # 基金服务
│   ├── watchlist_service.py   # 自选股服务 (批量操作)
│   └── scrapers/        # 数据抓取器
│       ├── base.py            # BaseScraper[T], ScraperResult[T]
│       ├── akshare_scraper.py # A股行情 (Akshare)
│       ├── eastmoney_suggest_source.py # 东财搜索建议 (资产搜索用)
│       ├── etf_premium_scraper.py # ETF 折溢价抓取
│       ├── fund_scraper.py    # 基金数据 (Akshare)
│       ├── fund_nav_quote_source.py # 基金 NAV 行情源
│       ├── sina_quote_source.py # 新浪行情源
│       ├── eastmoney_quote_source.py # 东方财富行情源
│       ├── imf_scraper.py     # IMF 数据
│       ├── wgc_scraper.py     # WGC 黄金储备
│       ├── ria_scraper.py     # RIA 俄罗斯央行黄金储备
│       ├── exchangerate_source.py # ExchangeRate API 汇率源
│       └── frankfurter_source.py # Frankfurter API 汇率源
├── infra/
│   └── http_client.py   # HTTP 客户端封装 (aiohttp)
└── utils/
    ├── base_presenter.py  # Presenter 基类
    ├── asset_presenter.py # 资产搜索结果渲染
    ├── fund_presenter.py  # 基金/汇率渲染
    ├── gold_presenter.py  # 黄金渲染
    ├── quote_presenter.py # 行情渲染
    ├── presenter.py     # ConsolePresenter 组合 (Rich)
    ├── calc.py          # 计算工具
    ├── command.py       # 命令共享工具
    ├── currency.py      # 货币工具
    ├── logger.py        # 日志工具
    └── time_util.py     # 时间工具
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
```

### 数据库初始化

```bash
# 使用现有 PostgreSQL；首次建表时按需执行 data/migrations/ 中的 SQL
psql "$DATABASE_URL" -f data/migrations/<migration>.sql
```

## 数据库表结构 (V4)

| 表名                 | 说明                                                                  |
| -------------------- | --------------------------------------------------------------------- |
| `assets`             | 资产主数据 (code+market+asset_type 三元 PK, name, extra JSONB；股/基/指统一索引，基金细分在 extra.fund_type) |
| `gold_reserves`      | 央行黄金储备 (country_code+report_date PK, gold_tonnes)               |
| `gold_supply_demand` | 黄金供需 (year+quarter PK, 12 项供需指标)                             |
| `etf_premium_history` | ETF 折溢价历史 (etf_code+trade_date PK, close_price, nav, premium_rate) |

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
