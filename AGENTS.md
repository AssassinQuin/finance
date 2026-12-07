# AI Agent Development Guide

## Project Overview

FCLI 是一个小而美的自选行情/折溢价命令行工具：Python + async + SQLite（单文件 `~/.fcli/fcli.db`）。

**Version**: v6.0.0（2026-11-03 删除性重构：三命令面 / 单包平铺 / SQLite / 无 DI 容器）

## CLI（全部命令）

```bash
fcli                              # 默认：自选信号表（按今日涨幅降序）；低频数据读本地库，12 小时内不重拉
fcli --refresh                    # 强制刷新国债/估值/ETF 溢价与历史净值（绕过 TTL，历史全量重拉 5 年）
fcli signal                       # 完整自选信号表（与 fcli 共用同步门控）
fcli rates                        # 国债收益率 + 1/3/5 年分位（独立命令，每次重拉）
fcli watchlist add 513100 159612  # 纯代码添加；新代码自动回填历史价格/净值
fcli watchlist rm 513100 / ls / clear
fcli premium [codes] [--since YYYY-MM-DD]
                                  # 折溢价历史 + 今年/近3年/历史百分位
                                  # 默认 codes = watchlist 中的场内 ETF
fcli gold [--skip-imf] [--save DIR]
                                  # 黄金月度复核（新浪XAU日线/200日均线 + FRED/ECB宏观 + IMF央行净购金）
python -m fcli                    # 等价入口
```

## Architecture（src layout 单包平铺）

```
src/fcli/
├── cli.py             # Typer 入口：行情(默认)/watchlist/premium/gold 全部命令体
├── config.py          # Settings 单类平铺（.env FCLI_ 前缀覆盖；fred_api_key 兼容 FRED_API_KEY）
├── db.py              # aiosqlite 模块级 API：init/close/session + fetch/execute
├── models.py          # 全部 pydantic 模型（Asset/Quote/ETFPremiumHistory/AssetPricePoint + 3 枚举）
├── codemap.py         # code↔market/type/secid/sina码 唯一真相源
├── cache.py           # FileCache + AssetTypeCacheStrategy（按类型×交易时段 TTL）
├── quotes.py          # QuoteService（缓存→候选链→validate→落链）+ SourceRegistry + 模块单例
├── sources/           # 行情源子包（QuoteSourceABC + 4 源）
│   ├── eastmoney.py   #   东财实时（含全球指数批量）
│   ├── sina.py        #   新浪实时
│   ├── etf88.py       #   易天富盘中估算（ESTIMATE，非官方）
│   └── fund_nav.py    #   pingzhongdata 日净值（fundgz 已死的替代）
├── kline.py           # 日 K 双源（东财主/腾讯回退，不复权收盘价）
├── premium.py         # 折溢价：抓取对齐 + SQLite store + 百分位（CDF 语义）
├── gold.py            # 黄金月度复核：新浪XAU日线 + FRED/ECB宏观 + IMF央行储备（零新增依赖）
├── history.py         # 资产价格/净值历史：record_from_quotes(自动) + backfill + store
├── watchlist.py       # 持仓 service + FileStorage（~/.fcli/watchlist.json）
├── render.py          # Rich 表格/面板 + run_command
├── http.py / logger.py / times.py / exceptions.py / calc.py
```

**无 DI 容器**：各域模块底部模块级单例（`quote_service` / `premium_service` / `history_service` / `watchlist_service` / `file_cache`）。

## Key Semantics

### 行情源路由（能力声明 + 优先序）
- 每源声明 `supports(asset)` + `validate(quote)` + `data_kinds`；`SourceRegistry` 按 `quote_priority`（默认 eastmoney→sina→etf88→fund_nav）出候选链
- `Quote.data_kind`: realtime / estimate（盘中估算）/ daily_nav（日净值）
- validate 连续失败 ≥3 次 error 告警（上游改版观测）

### 折溢价口径（重要！）
- **官方口径**（fcli premium）：T 日收盘价 ÷ T 日官方单位净值。QDII 的 T 日净值含北京时间 T+1 凌晨收盘的美股，公布滞后 T+1~T+2
- QDII 净值滞后对齐已实证（513100 净值日收益 vs NDX 同日收益 r=0.996）
- App（IOPV/实时估算）口径 = 现价 ÷（最新官方净值 × 隔夜指数 × 汇率），两口径差 ≈ 隔夜美股波幅

### 存储
- SQLite `~/.fcli/fcli.db`（WAL），5 张表：`etf_premium_history`、`asset_price_history`、`treasury_yield_history`、`index_valuation_history`、`sync_state`（日期 ISO TEXT）
- **低频数据同步门控**（`fcli` / `fcli signal` 共用）：`sync_state(key, synced_at, scope)` 记溢价+净值历史 / 国债 / 估值三类上次整类成功的时间；`FCLI_SYNC_TTL`（默认 12h）内直接读本地库，失败不盖章、写进汇总行、下次重试；溢价与价格/净值历史**按代码增量**（起点 = 本地库该代码最新一条权威数据的日期，含当日；行情快照行不算），`fcli --refresh` 全部全量重拉 5 年；价格历史里混了净值行的代码（K 线失败时被净值回退写过）每次同步都全量重拉 K 线，把收盘价盖回去
- **db.session() 必须包住 DB 访问**：aiosqlite 连接线程非 daemon，不 close 阻塞进程退出
- 旧 PG（asyncpg）已弃用；同库其他项目（novels 等）的表未动

## Datetime / Code

- `fcli.times`: now_for_market / utcnow / is_trading_hours（CN/HK/US）
- 代码转换一律走 `codemap`（infer_market/infer_type/to_eastmoney_secid/to_sina_code/is_likely_listed/is_fund_ambiguous）

## Testing（86→91 用例，关键多维覆盖）

```bash
python -m pytest tests/ -q        # ~91 用例
```

- `tests/test_cli.py` 固化三命令面（防功能蠕变）
- 每域核心行为：路由回退/缓存/探针改判/对齐/百分位/回填失败隔离
- 用户方针：**不要堆测试用例，关键功能多维度即可**

## Code Quality

- 改动后必须 `ruff check --fix && ruff format`
- mypy 严格配置沿用（`mypy_path = "src"`）
- 提交 conventional commits；禁止 `--no-verify`（git-guard）

## V6 重构记录（2026-11-03）

- 删除链：gold / fx / market search·detail·update / fund / assets 主数据 / DI 容器 / BaseStore / PG 层
- 依赖：-asyncpg -akshare -pandas -bs4，+aiosqlite
- 入口：run.py → `fcli` / `python -m fcli`
- spec: `docs/superpowers/specs/2026-11-03-fcli-rebuild-v6-design.md`
- plan: `docs/superpowers/plans/2026-11-03-fcli-rebuild-v6.md`
