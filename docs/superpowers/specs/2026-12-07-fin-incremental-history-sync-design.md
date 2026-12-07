# fin 历史同步改为按代码增量 设计

**日期**: 2026-12-07
**状态**: 已实现并验证，未合并（2026-12-07 用户指示"依此执行"；做法由设计者选定，见第 3 节；分支 `worktree-fin-local-cache` 并不并进 main 待用户决定）
**规模**: 小改动（`history.py`、`premium.py` 各加一个开关，`cli.py` 的 `_auto_refresh` 改调用，测试 6 条）
**基线**: 分支 `worktree-fin-local-cache`（9df73c6）
**修订**: 2026-12-07 实跑后改了价格/净值历史的起点规则（4.1、4.4 第三条），起因见第 5 节

## 1. 背景与目标

2026-12-04 的本地缓存设计里，国债改成了按页增量，但溢价和价格/净值历史到期同步时仍然重拉 5 年窗口。用户的要求：更新应该是最小增量，而不是全量；时间看本地数据库最新更新时间，从这个时间窗口更新。

### 目标

1. 溢价历史、价格/净值历史：同步时每只代码只补本地库之后的数据，起点是该代码在本地库最新一条数据的日期（含当日）。
2. 库里没有该代码的数据（新代码、全新库）：仍回填 5 年。
3. `fin --refresh`：除了绕过 TTL，历史类全量重拉 5 年，留一条修复路径。

### 非目标

- 净值下载量。净值源 pingzhongdata 是整文件，没有日期区间；增量只减少写库，减不了下载。换接口等于加一个新数据源，另议。
- 国债（已按页增量）和估值（一天一期）的写库量。
- 行情快照行的日期口径（见第 5 节）。
- `fcli premium` 命令（显式传 `--since`，不变）；`watchlist add` 后的回填（新代码本来就没有历史，仍是全量）。

### 反目标

- 起点取到行情快照行，漏掉中间几天的净值。
- 到期同步时因为窗口内没有新数据，被门控误判成"溢价缺失"。

## 2. 事实（2026-12-07 本地库实测）

- `asset_price_history` 里 5 只基金有今天（12-07）的行，`source='quote'`，是行情快照：价格其实是上周五的净值。真实净值（`source='pingzhongdata'`）只到 12-04。
- `etf_premium_history` 里 159612、159659 最新到 12-03，11:49 全量重拉之后还是 12-03：12-04 的净值还没公布，溢价记录要等净值。所以溢价的起点只能看溢价表自己的最新日期，不能借用价格表的（价格表里 K 线已经到 12-07）。
- K 线两个源都支持起止日期（东财 `beg`/`end`，腾讯 `begin,end,count`）；净值源是整文件。
- 分支上 `_auto_refresh` 对两类都传 `five_years_ago`。

## 3. 方案

| 方案 | 权衡 |
|---|---|
| **A. 服务层解析起点，`cli` 只传开关（已选）** | `backfill(..., incremental=True)`、`update_history(..., incremental=True)`：每张表自己知道"我的数据到哪了"；`cli._auto_refresh` 只多一个 `full` 开关，两段 try 的失败汇总不动；现有 `_auto_refresh` 测试桩不用改结构 |
| B. `cli` 查库算出每只代码的起点，逐只调用服务 | 服务不用改，但 `_auto_refresh` 要拆成逐只循环，失败汇总跟着变 |
| C. 把 `since=None` 的含义改成"自动增量" | 最省参数，但悄悄改了默认值的意思，`watchlist add` 和 `fcli premium` 都受影响 |

## 4. 设计

### 4.1 价格/净值历史（`src/fcli/history.py`）

- `AssetPriceHistoryStore.latest_authoritative_dates(codes: list[str]) -> dict[str, dict[str, date]]`：每只代码各个权威来源最新一条数据的日期，形如 `{code: {source: 日期}}`，只算 `source != 'quote'` 的行（K 线、净值源写的）。没有权威数据的代码不在返回的字典里。
- `AssetHistoryService.backfill(assets, since=None, *, incremental=False)`：`incremental=True` 时由 `_incremental_starts` 定每只的起点：
  - 净值路径，以及 K 线失败后的净值回退：本地库有权威行就从最新一条那天（含）起补，没有则用 `since`。
  - K 线路径：该代码的行全部来自 K 线才从最新一条起补；没有行，或者混了净值来源的行，用 `since` 全量重拉。
- 净值/K 线路由、失败隔离、-1 的约定都不变。

### 4.2 溢价历史（`src/fcli/premium.py`）

- `ETFPremiumService.update_history(codes=None, start_date=None, *, incremental=False)`：`incremental=True` 时，每只的起点取 `get_latest(codes)` 里该代码的日期，没有则用 `start_date`。
- `gather_premium_history(scraper, codes, start_date, start_by_code=None)`：有该代码的日期就用它，否则用 `start_date`。

### 4.3 调用方（`src/fcli/cli.py`，分支版本）

- `_auto_refresh(assets, *, full=False)`：两类都传 `incremental=not full`；`since`/`start_date` 仍是 5 年前，给库里没有数据的代码兜底。
- `_sync_history(assets, *, full=False)`；门控里传 `full=force`。
- `--refresh` 的帮助文案写明"历史全量重拉 5 年"。

### 4.4 两个口径的理由

- **起点含当日。** 到期同步时窗口内可能还没有新交易日。从最新一条（含）起补，至少会重取这一条，不会因为"没取到记录"被门控判成失败。当天盘中的 K 线行是临时价，重取一次才会被收盘价覆盖。
- **排除行情快照行。** 以 12-07 的快照行为起点，就取不到 12-04 之后公布的净值；隔几天再同步会漏掉中间几天。
- **K 线路径遇到净值行要全量。** 既有代码在 K 线失败时会回退到净值源，而净值源对场内 ETF 也有数据，于是用净值盖掉了收盘价。改动之前每次同步都是全量，下一次就自动盖回来了；增量只重写最新一行的话，那些行会一直是错的。所以行里混了净值来源就全量重拉，让 K 线盖回去。反过来，增量模式下净值回退只补最新那天起，不会一次盖掉整段收盘价。

### 4.5 测试（关键功能多维度，不堆用例）

1. store：`latest_authoritative_dates` 按来源返回，忽略 `source='quote'` 的行；只有快照行的代码不算有数据。
2. `backfill(incremental=True)`：净值和 K 线两条路径各验一次起点；库里没有的代码从 `since` 起；混了净值行的代码走 K 线全量。
3. `backfill(incremental=True)` 下 K 线失败后的净值回退：只补最新那天起。
4. `update_history(incremental=True)`：按溢价表自己的最新日期。
5. `_auto_refresh`：默认增量；`full=True` 时全量 5 年。
6. 门控：`force=True` 把 `full=True` 传到历史同步。

### 4.6 验收

- 分支上全量测试通过（基线 119 条）。
- ruff、mypy 不新增。
- 用本地库副本实跑一次到期同步：每只代码只重写最新日期及之后的行，净值整文件照旧下载。

## 5. 发现但不在本次范围

- **K 线失败时用净值盖掉场内 ETF 的收盘价（既有行为）。** 2026-12-07 实跑 `--refresh` 时东财和腾讯的 K 线连续失败，`backfill` 回退到净值源，两只 ETF 五年的收盘价被净值覆盖，而且回退算成功、不报失败。本次只保证下一次同步能把行盖回来；净值源多出来的非 K 线交易日（成立前、年末的净值日）不会被清掉，这样的代码每次同步都会全量拉一次 K 线（2026-12-07 实跑 `--refresh` 遇上 K 线失败：159612 多出 12 个只有净值的日期，159659 多出 5 个）。建议另做：该代码已有 K 线行时，K 线失败直接报失败（R12），不回退。
- `record_from_quotes` 给日净值行情的快照行盖的日期是"今天"，不是净值自己的日期。盘中或周末跑 `fin` 会留下一条日期错标的行：交易日那条等真实净值公布后被覆盖，周末那条不会。建议单独修。

## 6. 文档

`AGENTS.md`、`README.md` 的同步规则各补一句：按代码增量，`fin --refresh` 全量重拉 5 年。
