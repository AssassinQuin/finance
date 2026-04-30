# fcli 数据库重构开发文档

> 创建时间: 2026-04-30
> 分支: refactor/20260430-db-restructure
> 状态: 进行中

## 背景

fcli v0.2.0 共 9 张数据库表，经分析发现 3 张表只写不读（quotes、fund_scales、cache_entries），2 张 Hybrid 层（HybridCache、HybridStorage）PG 分支基本不被实际使用。保留的 6 张表也存在冗余字段。

## 任务概览

```
Task 1: 保存记忆 + 生成文档 + 切分支          ✅
Task 2: Phase 1 - 删除冗余表和代码             ⬜ (blocked by 1)
Task 3: Phase 2 - 重构保留表结构               ⬜ (blocked by 2)
Task 4: Phase 3 - 统一 Store 基类              ⬜ (blocked by 3)
Task 5: Phase 4 - 简化缓存和存储层             ⬜ (blocked by 4)
Task 6: Phase 5 - 清理引用 + 更新迁移脚本       ⬜ (blocked by 5)
Task 7: Phase 6 - 验证 + 测试                  ⬜ (blocked by 6)
```

---

## Phase 1: 删除冗余表和代码

### 删除的表
| 表 | 原因 |
|---|------|
| `quotes` | 只写不读。QuoteService 走 scraper→cache→展示，从不从 DB 读历史行情 |
| `fund_scales` | 只写不读。FundDetail.get_detail() 无调用者 |
| `cache_entries` | HybridCache 总降级到 FileCache，PostgresCache 形同虚设 |

### 删除的文件
- `fcli/core/stores/quote.py` — 整个 QuoteStore

### 精简的文件
- `fcli/core/cache.py` — 删除 PostgresCache + HybridCache，保留 FileCache
- `fcli/core/storage.py` — 删除 PostgresStorage + HybridStorage，保留 FileStorage
- `fcli/core/models/fund.py` — 删除 FundScale、FundDetail 模型
- `fcli/core/models/__init__.py` — 移除已删模型导出
- `fcli/core/stores/fund.py` — 删除 save_scale()、get_scale_history()、get_stale_funds()
- `fcli/services/quote_service.py` — 移除对 QuoteStore 的写操作
- `fcli/services/fund_service.py` — 移除 scale 相关逻辑

---

## Phase 2: 重构保留表结构

### gold_reserves (精简 3 字段)

```sql
-- 旧
id SERIAL, country_code, country_name, gold_tonnes, report_date,
data_source, fetched_at, created_at, updated_at

-- 新
id SERIAL, country_code, country_name, gold_tonnes, report_date,
data_source, fetched_at
-- 去掉: created_at, updated_at (fetched_at 足够)
```

### gpr_history (精简 1 字段)

```sql
-- 旧
id SERIAL, country_code, report_date, gpr_index, index_type,
data_source, created_at

-- 新
id SERIAL, country_code, report_date, gpr_index, index_type, data_source
-- 去掉: created_at
```

### fx_rates (精简 3 字段)

```sql
-- 旧
id SERIAL, base_currency, quote_currency, rate, rate_time,
data_source, created_at

-- 新
id SERIAL, base_currency, quote_currency, rate, fetched_at
UNIQUE(base_currency, quote_currency)
-- 去掉: rate_time(用fetched_at), data_source(固定), created_at(重复)
```

### gold_supply_demand (精简 2 字段)

```sql
-- 去掉: created_at, updated_at
-- 其余字段保留（宽表合理，所有供需指标都有实际展示用途）
```

### watchlist_assets (精简 5 字段)

```sql
-- 旧 (11列)
id SERIAL PK, code, api_code, name, market, type, asset_type,
extra(JSON), is_active, added_at, updated_at

-- 新 (6列)
code VARCHAR PK, name, market, type, extra(JSONB), added_at
-- 去掉: id(code做PK), api_code(放extra), asset_type(与type重复),
--        is_active(硬删除), updated_at(无用)
```

### funds (精简 6 字段)

```sql
-- 旧 (14列)
fund_code PK, fund_name, fund_name_short, fund_type, market,
invest_type, management_fee, custody_fee, fund_company,
tracking_index, inception_date, listing_date, is_active, extra(JSON)

-- 新 (8列)
fund_code PK, fund_name, fund_type, market, invest_type,
management_fee, custody_fee, fund_company, extra(JSONB)
-- 去掉: fund_name_short(放extra), tracking_index(放extra),
--        inception_date(放extra), listing_date(放extra), is_active(无soft delete)
```

---

## Phase 3: 统一 Store 基类

```python
# fcli/core/stores/base.py
class BaseStore[T: BaseModel]:
    """统一 Store 基类，封装 DB 可用检查 + 模型转换"""
    table: str
    model: type[T]

    async def _fetch_one(self, sql: str, *args) -> T | None
    async def _fetch_all(self, sql: str, *args) -> list[T]
    async def _execute(self, sql: str, *args) -> bool
    async def _execute_many(self, sql: str, args_list: list) -> int
```

每个 Store 继承基类，只写业务 SQL，不再重复 DB 检查和转换逻辑。

---

## Phase 4: 简化缓存和存储层

### 缓存
- `cache.py` → 只保留 `FileCache`，实现 `CacheABC`
- 删除 `PostgresCache`、`HybridCache`
- `container.py` 中 `cache` 属性直接返回 `FileCache()`

### 存储
- `storage.py` → 只保留 `FileStorage`，实现 `StorageABC`
- 删除 `PostgresStorage`、`HybridStorage`
- `container.py` 中 `storage` 属性直接返回 `FileStorage()`

---

## Phase 5: 清理引用 + 更新迁移脚本

- `container.py` — 移除 QuoteStore、PostgresCache、HybridCache 等引用
- `models/__init__.py` — 移除 FundScale、FundDetail、WatchlistAssetDB(若精简)
- `services/quote_service.py` — 移除 quote_store 相关逻辑
- `services/fund_service.py` — 移除 scale 相关
- 新建迁移脚本 `fcli/scripts/migrate_v4.py` — DROP 旧表 + CREATE 新表

---

## Phase 6: 验证 + 测试

```bash
ruff check fcli
ruff format fcli
mypy fcli
pytest
```

---

## 风险与约束

1. **数据迁移**: 重构表结构需要数据迁移脚本，需处理已有数据
2. **PostgreSQL 可选**: 当前设计 PG 是可选的（降级到文件），重构后应保持这个特性
3. **extra JSONB 字段**: 需确保从 extra 中读取数据的逻辑正确
4. **watchlist 硬删除**: 从软删除改为硬删除，需确认无历史查询依赖 is_active
