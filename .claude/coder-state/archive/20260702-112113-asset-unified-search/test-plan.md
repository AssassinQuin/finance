# Test Plan: 资产统一模糊搜索重构

## 1. 高危代码识别

| 改动位置 | 高危类型 | 原因 | 必测 |
|---|---|---|---|
| `AssetMasterStore.search` SQL 排序 | 逻辑复杂 | 5 层 ORDER BY + pg_trgm similarity；用户感知的「茅台=茅台」直接落在此 | ✅ property |
| `AssetMasterStore.upsert_batch` | IO + 幂等 | ON CONFLICT 三列 PK；重复执行必须等价 | ✅ property |
| `AssetMasterStore.mirror_funds` | 数据流向 | funds → asset_master 单向；反向 = 数据损坏 | ✅ property |
| `AssetSearchService.search` | 控制流 | DB hit / miss / suggest-fail 三分支；最易回归 | ✅ unit |
| `WatchlistService.add_by_search` (0 结果) | R12 显性化 | 当前 `add_assets` 静默成功（line 61-65），本次必须修 | ✅ unit |
| `EastmoneySuggestSource` MktNum/KindType 解析 | 外部 API 编码 | 0/1/116/105 → CN/HK/US；错位 = 数据落错库 | ✅ unit + 表驱动 |
| akshare 列名映射 (5 函数) | 外部 schema 漂移 | df 列名硬编码，akshare 升级即崩 | integration |
| `refresh-master` 部分失败 | R12 + 容错 | 1 市场挂了不能拖累其他；返回 `{market: rows|-1}` | integration |

## 2. Vertical Tracer-Bullet Cycles（v6.2 反 horizontal）

每个 cycle = test→impl 配对，**完成一个再写下一个**。学到的反哺后续。

### Cycle S1: store + model（tracer bullet，最高价值）
- Test: `test_search_exact_code_ranks_first` (RED→GREEN)
  - 贯穿：migration SQL → `AssetMaster` model → `AssetMasterStore.search` → 真实 PG
  - 用 `db_setup` fixture（已有），seed 10 行；assert `code='600519'` query → 茅台 rank #1
- Test: `test_upsert_batch_idempotent` —— 两次 upsert 同 list，row count 不变
- Test: `test_pk_uniqueness_three_tuple` —— `(600519,CN,STOCK)` 与 `(600519,CN,FUND)` 共存

### Cycle S2: search sort 全 property（S1 学到排序结构后细化）
- Test: `test_sort_stock_before_index_before_fund` —— 同 name 同 score，STOCK 先
- Test: `test_sort_name_prefix_before_contains` —— `茅台%` 排在 `%贵州茅台%` 前
- Test: `test_sort_shorter_name_first` —— 同 type 同 score，name 短的先
- Test: `test_filter_by_asset_types_and_markets`

### Cycle S3: mirror_funds（单向数据流，独立 vertical）
- Test: `test_mirror_funds_inserts_fund_rows` —— funds 有 5 行 → asset_master 多 5 行 FUND
- Test: `test_mirror_funds_does_not_touch_funds_table` —— funds row count 不变（property）
- Test: `test_mirror_funds_idempotent` —— 调两次等价一次

### Cycle S4: suggest source（外部 API）
- Test: `test_suggest_parses_mktnum_to_market` —— 表驱动：`{1:CN, 0:CN, 116:HK, 105:US}`
- Test: `test_suggest_parses_kindtype_to_asset_type`
- Test: `test_suggest_http_failure_returns_empty_and_logs` —— R12，不抛错阻塞主流程
- Mock：`responses` 库注入 eastmoney JSON

### Cycle S5: search service 编排
- Test: `test_search_db_hit_skips_suggest` —— DB ≥3 条 → suggest 不被调（mock assert_not_called）
- Test: `test_search_db_miss_triggers_suggest_and_upserts` —— DB 0 条 → suggest 1 次 + upsert_batch 1 次 + re-search
- Test: `test_search_suggest_failure_returns_db_results` —— suggest 抛错 → 返回原 DB 结果（不阻塞）

### Cycle S6: watchlist add（R12 修复 + UX）
- Test: `test_add_by_search_single_result_auto_adds`
- Test: `test_add_by_search_many_results_returns_picker` —— 不直接 add
- Test: `test_add_by_search_zero_results_raises` —— `AssetNotFoundError`（R12，**回归 guard**）
- Test: `test_add_assets_unknown_code_raises_not_silent_success` —— 修当前 line 61-65 静默 bug

### Cycle S7: refresh-master（integration，最后）
- Test: `test_refresh_master_partial_failure_continues` —— mock akshare CN 抛错 → HK/US 仍完成；返回 `{'cn': -1, 'hk': N, 'us': M}`
- Test: `test_refresh_master_all_failures_raise` —— R12
- Test: `test_refresh_master_idempotent` —— 跑两次 row count 不变

### Anti-horizontal 警告
- ❌ 先写完 S1-S7 全部 test 再 impl
- ✅ S1 完整（test→impl），**实际跑一下** `EXPLAIN ANALYZE` 看 pg_trgm 是否生效，再决定 S2 排序 test 的输入边界
- **Never refactor while RED**：所有 cycle GREEN 后才动 store/service

## 3. Property 测试（高价值，金融/不变量）

| Property | 输入域 | 不变式 |
|---|---|---|
| `upsert_batch_idempotent` | 任意 AssetMaster list | `count(upsert(L)) == count(upsert(L)+upsert(L))` |
| `search_exact_code_first` | query ∈ 已存 code | 该 code 必为结果 #1 |
| `search_sort_type_priority` | 同 name 同 score 三类 | STOCK.index < INDEX.index < FUND.index |
| `mirror_funds_unidirectional` | 任意 funds 表状态 | mirror 前后 funds row count + checksum 不变 |
| `search_filter_compose` | types+markets 任意组合 | 结果集 ⊆ 过滤条件 |

## 4. Fixtures

| Fixture | 范围 | 内容 |
|---|---|---|
| `db_setup` | session（已存在） | 真实 PG，复用 |
| `asset_master_seed` | function | 清表 + 插 20 行（CN/HK/US × STOCK/FUND/INDEX）|
| `funds_table_seed` | function | funds 表插 5 行（mirror 测试用）|
| `mock_eastmoney_suggest` | function | `responses` 注入 canned JSON（MktNum/KindType 各分支覆盖）|
| `mock_akshare_cn_throw` | function | patch `ak.stock_zh_a_spot_em` 抛 `ConnectionError` |
| `sample_assets` | module | 30 个 `AssetMaster` 工厂（不同 market/type 组合）|

## 5. Mock 策略

- **DB：不 mock**（用真实 PG，已有 `db_setup`）。pg_trgm similarity 行为无法在 mock 验证。
- **akshare：patch `asyncio.to_thread` 调用点**，返回 canned DataFrame。
- **eastmoney：用 `responses` 库**（已在依赖），注入 JSON。
- **时间：用 `freezegun`** 测 `updated_at`（mirror idempotency 需要）。

## 6. 测试范围（补充）

### Performance
- `AssetMasterStore.search` p99 < 100ms（seed 16k 行后，property + benchmark）
- `refresh_master` A股 < 60s / 美股 < 120s（integration，可手动）

### 不需要测试
- `core/container.py` 三个 property（懒加载 + import，单行代码）
- CLI `typer` 参数解析（框架保证）
- migration SQL 文件本身（手动 smoke）

## 7. 覆盖率要求

- 新文件 branch coverage ≥ 85%
- `AssetMasterStore.search` / `AssetSearchService.search`：**100% branch**（sort + fallback 全分支）
- `WatchlistService.add_by_search` 0/1/many 三分支全覆盖
- 不强求 `refresh_master` 全市场 happy path（akshare 慢，integration 手动触发）

## 8. 执行顺序（Phase 4 spawn）

按 vertical cycle 严格顺序：S1 → S2 → S3 → S4 → S5 → S6 → S7。
S3/S4 可并发（互不依赖）；S5 强依赖 S2+S4；S7 最后。

## 9. 手动 smoke checklist（Phase 4 后）

```bash
docker compose up -d
psql -d fcli -f data/migrations/20260702_01_asset_master.sql
fcli data refresh-master
fcli watchlist add 茅台          # 股票 picker
fcli watchlist add 沪深300         # ETF + INDEX
fcli watchlist add 600519         # 直接加
fcli watchlist add 不存在          # AssetNotFoundError（R12 验证）
psql -d fcli -c "SELECT COUNT(*) FROM asset_master WHERE asset_type='FUND'"  # mirror 验证
```
