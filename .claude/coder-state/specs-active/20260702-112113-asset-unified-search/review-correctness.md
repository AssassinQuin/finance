## Correctness Review

**Verdict**: NEEDS_FIX（3 BLOCKER + 2 HIGH + 2 MEDIUM）

整体搜索 SQL / 服务编排 / mirror 方向基本符合 design，44 条单测通过。但发现 3 个会导致功能失效或数据写入失败的 BLOCKER，必须在交付前修复。

### Findings

#### [BLOCKER] F-001: `_prompt_select` 的 "q 取消" 永远无法触发 —— 用户陷入重新输入循环
- **File**: `fcli/commands/watchlist.py:156-166`
- **Bug**: `IntPrompt.ask` 在用户输入 "q"（或任何非整数）时不会返回 `None`。rich 的 `PromptBase.__call__` 源码（v0.x）显示：`process_response` 抛 `InvalidResponse` → `on_validate_error` 打印错误 → `continue` 重新循环。代码里 `if raw is None or raw < 1 ...` 的 `raw is None` 分支永远不成立（`IntPrompt` 返回类型是 `int`，不是 `Optional[int]`），`default=1` 只在用户**直接回车（空输入）**时生效。
- **Impact**: 多结果交互模式 UX 完全失效——用户输入 "q" 会被无限重新提示"请输入合法整数"，只能 Ctrl+C 退出。"输入序号选择（q 取消）" 的 docstring 是错的。
- **Fix**: 改用 `rich.prompt.Prompt.ask`（返回 str），手动 `str.isdigit()` 解析；或捕获 `KeyboardInterrupt`。例如：
  ```python
  from rich.prompt import Prompt
  raw = Prompt.ask("[bold]输入序号选择（q 取消）[/bold]", default="1")
  if raw.strip().lower() in ("q", "quit", "cancel"):
      return None
  if not raw.strip().isdigit():
      return None
  idx = int(raw) - 1
  if idx < 0 or idx >= len(candidates):
      return None
  return candidates[idx]
  ```

#### [BLOCKER] F-002: numpy 数值类型破坏 `upsert_batch` 的 `json.dumps`
- **File**: `fcli/services/scrapers/akshare_scraper.py:230-256`（`_df_to_assets`）+ `fcli/core/stores/asset_master.py:212-232`（`upsert_batch`）
- **Bug**: akshare 返回的 DataFrame 数值列是 `numpy.int64 / numpy.float64`。`_df_to_assets` 的 `extra_cols` 循环直接把 `row.get(col)`（numpy 标量）塞进 `extra: dict`。后续 `upsert_batch` 调用 `json.dumps(a.extra, ensure_ascii=False)` 抛 `TypeError: Object of type int64 is not JSON serializable`。
- **验证**：`python -c "import json, numpy as np; json.dumps({'x': np.int64(1)})"` → `TypeError`。
- **Impact**: `fcli data refresh-master` 在美股 scrape（`extra_cols=("简称",)`）暂时安全（"简称" 是 str），但只要未来任一 extra_col 是数值（如 `总市值` / `涨跌幅` / `流通市值`，A股 df 里全是 numpy float），整个 batch 写入失败 → 该市场返回 -1。属于"埋点 bug"，一旦扩展 extra_cols 立即引爆；即便现在 A 股 `代码/名称` 之外的列也会被 pandas 解析为 numpy 类型，若后续被加入 extra 即崩。
- **Fix**: 在 `_df_to_assets` 转换时强制 python 原生类型：
  ```python
  if pd.api.types.is_integer_dtype(val) or isinstance(val, (np.integer,)):
      val = int(val)
  elif isinstance(val, (np.floating,)):
      val = float(val)
  elif isinstance(val, (np.bool_,)):
      val = bool(val)
  extra[col] = val
  ```
  或更简单：`extra[col] = json.loads(json.dumps(val, default=str))`。

#### [BLOCKER] F-003: GLOBAL 指数加入 watchlist 时 market 被错判为 US，secid 转换会抛异常
- **File**: `fcli/services/scrapers/akshare_scraper.py:335-352`（`scrape_global_indices` 写入 `Market.GLOBAL`）+ `fcli/core/code_mapper.py:19-33`（`infer_market` 从不返回 GLOBAL）+ `fcli/services/watchlist_service.py:118-137`（`add_asset_master`）
- **Bug**: `scrape_global_indices` 把 `.DJI / SPX / N225` 存为 `Market.GLOBAL`。但 `WatchlistService.add_asset_master` 调 `code_mapper.create_asset(master.code)`（line 126），`infer_market("DJI")` 走 `code.isalpha()` 分支返回 `Market.US`，然后 `model_copy(update={"market": master.market})` 又**覆盖**回 `Market.GLOBAL`。然而 `scaffold.api_code` 已被 `to_sina_code("DJI", Market.US)` 错误算成 `gb_dji`（美股新浪格式），后续 quote 拉取会失败或拿错数据。更糟：`to_eastmoney_secid(api_code="gb_dji", market=GLOBAL)` 会执行 `"gb_dji".split(".")[1]` → `IndexError: list index out of range`。
- **Impact**: 用户搜索 ".DJI / 沪深300指数" 等 INDEX 选中后，`add_asset_master` 生成的 `Asset.api_code` 是错的；若 quote 流程走 eastmoney secid 转换会抛 `IndexError`，整个 watchlist 行情查询连锁失败。
- **Fix**: `add_asset_master` 不要走 `code_mapper.create_asset`（它假设 code→market 可静态推断，对 GLOBAL/INDEX 不成立）。应直接构造 `Asset`：
  ```python
  from ..core.models import Asset
  # GLOBAL 指数无统一 api_code 规则；先留 code 本身，由 quote source 适配
  asset = Asset(
      code=master.code.upper(),
      api_code=master.code.upper(),  # 或专门的 index api_code 映射
      name=master.name,
      type=master.asset_type,
      market=master.market,
  )
  ```
  或在 `code_mapper` 加 `infer_market` 对 GLOBAL INDEX 符号的特例分支。

#### [HIGH] F-004: `set_limit(0.15)` 在连接池下不保证作用于随后的 `fetch_all` 连接
- **File**: `fcli/core/stores/asset_master.py:156-170`
- **Bug**: `Database.execute("SELECT set_limit(0.15)")` 从 pool `acquire` 一个连接、设置 `pg_trgm.similarity_threshold`（per-session GUC）、释放回池。紧接着的 `Database.fetch_all(_SEARCH_SQL, ...)` 重新 `acquire` —— asyncpg 池不保证拿到同一个连接。若拿到另一连接，阈值默认值（0.3）生效，`code % $1 OR name % $1` 会少匹配很多行（spec §5 "茅台" 类短查询可能 0 命中）。
- **Impact**: 搜索 recall 不稳定：相同查询在不同时刻结果不同（取决于池连接复用情况）。fund.py:127 存在完全相同 bug（历史问题）。
- **Fix**: 用单次 `Database.fetch_all` 在 SQL 内联 `set_limit`，或包在事务里：
  ```python
  # 方案 A：放在同一 acquire（需要 Database 暴露 connection context）
  # 方案 B：SQL 前缀
  sql = "SELECT set_limit(0.15); " + _SEARCH_SQL  # asyncpg 不支持多语句，需分开
  # 方案 C（推荐）：SET LOCAL + 事务
  async with Database.transaction():
      await Database.execute("SELECT set_limit(0.15)")
      rows = await Database.fetch_all(_SEARCH_SQL, ...)
  ```
  或使用 `set_config('pg_trgm.similarity_threshold', '0.15', true)` 内联到 `_SEARCH_SQL` 头部（但 asyncpg 单语句限制）。最简实践：把 `set_limit` 移到 `fetch_all` 之前的同一 connection 上下文。

#### [HIGH] F-005: `mirror_funds` 的 `funds.extra` JSONB 兼容性未验证
- **File**: `fcli/core/stores/asset_master.py:76-93`（`_MIRROR_SQL`）
- **Bug**: `COALESCE(f.extra, '{}'::jsonb)` 假设 funds 表有 `extra` 列且类型是 jsonb。需核实 funds 表 schema 是否真的有 `extra JSONB`。若 funds.extra 是 TEXT 或不存在，SQL 会抛 `column f.extra does not exist` 或类型不匹配，整个 mirror 失败 → `refresh_master` 返回 `funds_mirror: -1`（R12 至少显性化了）。
- **验证命令**：`\d funds` in psql，或查 `data/migrations/*fund*.sql`。
- **Impact**: 若 funds schema 不符，所有 FUND 镜像同步失败，搜索 funds 时 0 命中（必须靠 suggest 兜底）。
- **Fix**: 确认 funds.extra 列存在；若不存在，改 `COALESCE(f.extra, '{}'::jsonb)` 为 `'{}'::jsonb` 或显式构造。

#### [MEDIUM] F-006: `upsert_batch` 返回值是"尝试数"而非"实际变更数"
- **File**: `fcli/core/stores/base.py:82-90`（`_execute_many`）→ `asset_master.py:212`
- **Bug**: `Database.execute_many` 文档明确说 "asyncpg's executemany returns None, so we return `len(args_list)`"。即 `upsert_batch` 永远返回输入条数，即便全部是 NO-OP 的冲突。`refresh_master` 的日志 `upserted N rows` 措辞误导（实际是 attempted）。
- **Impact**: CLI `fcli data refresh-master` 表格显示的数字是"处理条数"不是"新增/变更条数"，第二次刷新显示同样的 5000 会让用户误以为每次都在写。功能不破，但 R12 显性化打折扣。
- **Fix**: 日志措辞改 "processed N rows"，或 `executemany` 后查 `count(*)` 差异。

#### [MEDIUM] F-007: `_add_by_code` 路径下，A股代码 6 位但 HK 5 位代码冲突
- **File**: `fcli/commands/watchlist.py:55-67`（`_CODE_PATTERN`）
- **Bug**: `\d{1,6}` 同时匹配 5 位 HK 和 6 位 CN，没问题。但**美股 5 位字母代码与"名称"边界模糊**：`fcli watchlist add ABCD` 会被判为代码（`[A-Z]{1,5}`），走 `_add_by_code` → `add_assets(["ABCD"])` → `_enrich_or_fail` 调 `search("ABCD")`。若 ABCD 不存在，抛 `AssetNotFoundError`。但中文短名如 "白酒" 不会被判为代码（非 ASCII），正确走搜索路径。问题在**英文名称**（如用户输入 "Apple"）—— `APPLE` 全大写会判为代码，"Apple" 混合大小写不会（`.upper()` 后变 `APPLE` 又会被判代码！line 67 `query.strip().upper()`）。
- **Impact**: 用户 `fcli watchlist add Apple` → `_looks_like_code("Apple")` 先 `.upper()` → "APPLE" → match → 走代码路径 → DB 未命中 → 抛 AssetNotFoundError，**永远不会触发模糊搜索**。spec §5 "茅台 / 沪深300" 中文路径 OK，但英文公司名 UX 破损。
- **Fix**: 不要 `.upper()` 后再判；保留原始大小写。或 `_looks_like_code` 仅对**纯大写或纯数字**的原始输入返回 True：
  ```python
  def _looks_like_code(query: str) -> bool:
      s = query.strip()
      if not s:
          return False
      # 仅当用户本就输入全大写 / 纯数字 / 含 . 后缀时，才判为代码
      if s != s.upper() and not s.isdigit():
          return False
      return bool(_CODE_PATTERN.match(s.upper()))
  ```

### Verification commands run
- `pytest tests/unit/test_asset_master_store.py test_asset_search_service.py test_watchlist_search.py test_eastmoney_suggest.py` → 44 passed
- `pytest tests/` → 1 pre-existing failure (test_commands.py::TestGoldCommand, click prog_name，与本次重构无关)
- `python -c "import json, numpy as np; json.dumps({'x': np.int64(1)})"` → `TypeError`（验证 F-002）
- 检查 rich `IntPrompt` 源码（venv/.../rich/prompt.py:289-301）→ 验证 F-001
- 检查 `code_mapper.infer_market` / `to_eastmoney_secid` → 验证 F-003

### R12 (failure explicitness) check
- ✅ `AssetSearchService.search` suggest 失败 `logger.warning` + 返回 DB 结果（不阻塞主流程，符合 design §9.5）
- ✅ `refresh_master` 单市场失败返回 -1，funds_mirror 单独 try/except
- ✅ `WatchlistService.add_assets` 在 `asset_search_service` 注入时，未知 code 显式抛 `AssetNotFoundError`（修复了原 R12 静默成功问题）
- ⚠️ `WatchlistService.add_assets` 在 `asset_search_service=None` 时**保留旧静默行为**（docstring 自承 backward-compat）—— 这违反 R12 严格语义，但 design §9.1 明确允许（"供 offline / 单元测试"）。建议至少 logger.warning。
- ⚠️ `AssetMasterStore.search` 在 DB 异常时返回 `[]` + `logger.error`（line 172-174）。问题：`[]` 与"DB 里确实没有该词"无法区分；上层 `AssetSearchService` 会因为 `len < 3` 触发 suggest 兜底，**所以业务上 OK**。但如果 DB 长时间挂掉，每次搜索都触发 suggest（网络兜底），应该有熔断。本次重构范围外。
- ⚠️ `_df_to_assets` 单行解析失败 `logger.debug` + continue（line 253-255）—— debug 级别偏低，刷新失败行多时不易察觉。建议 warning。

### 通过判定
NEEDS_FIX(3 BLOCKER + 2 HIGH)

最小必须修复集（按交付优先级）：
1. F-001（交互 UX 完全失效）
2. F-002（upsert_batch 会在扩展 extra 时炸）
3. F-003（GLOBAL INDEX 选不中）

F-004 / F-005 影响搜索 recall 和 funds 镜像，建议同批修。F-006 / F-007 可后续迭代。
