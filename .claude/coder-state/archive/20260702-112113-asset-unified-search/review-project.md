## Project Conventions Review

**Verdict**: PASS-WITH-FINDINGS

11 文件全部符合分层、DI、SQL、async、Pydantic v2 等核心硬约束；ruff/mypy 全绿。仅发现 4 处中度漂移与 2 处建议项，无 blocker。

### Findings (sorted: blocker > high > medium > low)

#### [MEDIUM] P-001: CLI 层访问 Presenter 的单下划线"私有"静态方法
- **File**: `fcli/commands/watchlist.py:179-180`
- **Convention violated**: R11 惯例优先 / 封装 — 直接调用 `ConsolePresenter._get_market_display` / `_get_type_display`（定义在 `utils/base_presenter.py:23,28`，单下划线按 Python 惯例是"内部 API"）
- **Note**: 这两个方法是 `@staticmethod`，且 `ConsolePresenter` 通过 `BasePresenter` 继承合法可用；不是硬违规。但 CLI 跨层调用下划线方法破坏了 presenter 的封装边界
- **Fix**: 在 `utils/base_presenter.py` 或 `presenter.py` 暴露 public 版本（去掉下划线或新建 `format_market_badge` / `format_type_badge`），或在 `watchlist.py` 内复制一份映射查表逻辑；推荐前者避免重复

#### [MEDIUM] P-002: `AssetSearchService.refresh_master` 用 `getattr` 字符串分发
- **File**: `fcli/services/asset_search_service.py:117-126, 141-148`
- **Convention violated**: R5 确定性逻辑不交模型 / R7 暴露冲突 — 用 `dict[Market, tuple[str, str]]` + `getattr(self._scraper, method_name)` 字符串分发，type-checker 看不见调用图，重命名 `scrape_cn_stocks` 时 mypy 不会报错
- **Note**: 这是有意设计（_refresh_one 是模板方法的 hook），但 5 个方法的 dispatch 完全可以写成显式 `if/elif` 或直接调 5 次，避免运行时反射
- **Fix**: 把 `market_scrapers` dict + getattr 改为显式 `await self._refresh_one(self._scraper.scrape_cn_stocks, "cn_stocks")`，方法引用传递而非字符串

#### [MEDIUM] P-003: `AssetMasterStore.search` 内运行时 `set_limit(0.15)` 副作用
- **File**: `fcli/core/stores/asset_master.py:156-159`
- **Convention violated**: R5 确定性逻辑不交模型 / store 单一职责 — 每次搜索都 `SELECT set_limit(0.15)` 改 session 级 pg_trgm 阈值，是隐式的全局状态修改。fund store 是否也这么做？不一致风险
- **Fix**: 改为连接初始化时设置一次（Database.session 进入时），或在 migration 里 `ALTER DATABASE SET pg_trgm.similarity_threshold = 0.15`；至少加注释说明"fund.py 也这样做"或"fund.py 不做，这里有意 diverge"

#### [MEDIUM] P-004: `mirror_funds` 的 `INSERT FROM SELECT` — 单表约束的边界
- **File**: `fcli/core/stores/asset_master.py:76-93`
- **Convention violated**: CLAUDE.md "No JOINs, single-table queries only" — 严格说 `INSERT ... SELECT FROM funds` 不是 JOIN，是 cross-table INSERT，但仍读写了第二张表
- **Note**: 设计上是有意为之（design.md §3.3 镜像策略），SQL 语句本身只对 `asset_master` 写入、对 `funds` 只读，符合"单表写入"精神。建议在文件头或方法注释里**显式声明**这一例外，避免被后续 reviewer 误判
- **Fix**: 在 `_MIRROR_SQL` 上方加注释 `# 例外：CLAUDE.md 禁 JOIN，但 INSERT FROM SELECT 非 JOIN；funds 只读，asset_master 单写，spec §3.3 已批准`

#### [LOW] P-005: `_safe_execute` 返回 `bool`，但 `upsert` 注释说"返回成功处理的行数"
- **File**: `fcli/core/stores/asset_master.py:198-210` vs `base.py:92-98`
- **Convention violated**: R12 显性化 / 文档一致性 — `AssetMasterStore.upsert` docstring 说"单条 upsert"，但实际返回 `_safe_execute` 的 `bool`；`upsert_batch` 返回 int（行数）。两个 upsert 返回类型不一致
- **Fix**: 统一为 `int`（成功 1 / 失败 0），或在 docstring 里写清楚"返回 bool 表示是否成功"

#### [LOW] P-006: `commands/data.py` 用 emoji `❌` / `✓`
- **File**: `fcli/commands/data.py:60`
- **Convention violated**: 项目全局风格 — 既有命令（watchlist / gold / gpr）查 `ConsolePresenter.print_success/warning/error`，不直接打 emoji。本次新增的 `❌` / `✓` 是第 2 套视觉风格
- **Fix**: 改用 `ConsolePresenter.print_warning` / `print_error` 风格或在 rich markup 里复用现有色彩约定；至少保持同文件内统一

### Tooling verification
- ruff check: **PASS** (0 issues in scope)
- ruff format --check: 5 files need formatting, **all OUT OF SCOPE** (gold_supply_demand.py / gpr.py / command.py / test_code_mapper.py / test_watchlist_service.py — 与本次 11 文件无关，pre-existing)
- mypy strict: **PASS** (0 issues)

### Convention drift summary

**符合项 (优秀)**:
- 分层完美：CLI (`commands/data.py`, `watchlist.py`) → Service (`asset_search_service.py`) → Store (`asset_master.py`)，无跨层
- DI 严格：`AssetSearchService.__init__` 三参 constructor 注入；`Container` 用 `@property` + `if self._X is None` 懒加载，与既有 service 完全一致
- `BaseStore[AssetMaster]` 正确继承，`_row_to_model` 实现，复用 `_safe_execute` / `_safe_execute_many` / `_fetch_one`
- SQL 全部模块级常量 (`_SELECT_SQL` / `_UPSERT_SQL` / `_SEARCH_SQL` / `_MIRROR_SQL`)，全部 asyncpg `$N` 风格
- 全 `async def` 带 `-> ReturnType`；中文 docstring 完整
- Pydantic v2 用 `Field(default=..., description="...")`，`AssetMaster.extra` 用 `default_factory=dict`
- `EastmoneySuggestSource` 失败返 `[]` + `logger.warning`（R12 兼容 design.md §9.5）
- `WatchlistService` 新 method `add_asset_master` / `add_by_search` 显式 `AssetNotFoundError`（R12 通过）
- Container 没有旁路 — 三个新 property (`asset_master_store` / `akshare_scraper` / `eastmoney_suggest_source` / `asset_search_service`) 全部用 lazy property
- migration `20260702_01_asset_master.sql` 用 `IF NOT EXISTS` 幂等，与既有 fund migration 一致

**漂移项**:
1. Presenter 私有方法跨层访问 (P-001)
2. service 层用 getattr 字符串分发而非显式调用 (P-002)
3. store 层运行时 `set_limit()` 改 session 状态 (P-003)
4. CLI 用 emoji 取代 Presenter (P-006)

均不影响功能与测试，但与既有惯例有轻微 diverge，建议在 merge 前评估是否返工。
