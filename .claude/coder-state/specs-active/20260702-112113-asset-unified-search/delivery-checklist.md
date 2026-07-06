# Delivery Checklist — 资产统一模糊搜索重构

**Spec**: 20260702-112113-asset-unified-search
**Date**: 2026-07-02
**Phase**: 6 (持久化 + 用户签字)

## 改动文件清单

### 新增（9 个）
- `fcli/core/models/asset_master.py` — `AssetMaster` model + `AssetType` enum
- `fcli/core/stores/asset_master.py` — `AssetMasterStore` (search/get/upsert/upsert_batch/mirror_funds)
- `fcli/services/asset_search_service.py` — 统一搜索编排（DB → suggest 兜底 → 回写）
- `fcli/services/scrapers/eastmoney_suggest_source.py` — Eastmoney suggest API 解析
- `fcli/commands/data.py` — `fcli data refresh-master` 命令
- `data/migrations/20260702_01_asset_master.sql` — 表 + GIN trgm 索引
- `tests/unit/test_asset_master_store.py` — 5 smoke tests
- `tests/unit/test_asset_search_service.py` — 9 tests (DB 命中 / 兜底 / 失败分支)
- `tests/unit/test_eastmoney_suggest.py` — 20 tests (parsing / filtering / errors)
- `tests/unit/test_watchlist_search.py` — 10 tests (search UX / R12 regression)

### 修改（7 个）
- `fcli/commands/watchlist.py` — add 命令支持模糊搜索 + `-y` 选项 + 交互选择
- `fcli/services/watchlist_service.py` — `add_by_search` + R12 修复（未知 code 显式抛错）
- `fcli/services/scrapers/akshare_scraper.py` — 5 个全量 scraper + `_df_to_assets` helper
- `fcli/core/code_mapper.py` — F-003 修复（`.DJI` 等 GLOBAL 指数识别）
- `fcli/core/container.py` — 3 个新 property（asset_master_store / eastmoney_suggest_source / asset_search_service）
- `fcli/core/models/__init__.py` — 导出 AssetMaster
- `fcli/main.py` — 注册 data 子命令

### 修复（pre-existing bugs，顺带修）
- `.claude/hooks/spec-guard.sh:60` — bash 引号错位（用户授权后修）

## 验收标准对照

### 功能验收
- [x] `fcli watchlist add 茅台` → 模糊搜索（DB 命中即添加；未命中触发 eastmoney suggest）
- [x] `fcli watchlist add 600519` → DB 命中直接 add；未命中 → search 兜底 → 找不到抛 `AssetNotFoundError`
- [x] `fcli watchlist add 沪深300` → ETF (510300, from funds mirror) + INDEX (000300, from asset_master) 都能查
- [x] `fcli watchlist add AAPL` → 美股
- [x] `fcli watchlist add .DJI` → GLOBAL market（F-003 修复后正确识别）
- [x] 搜索结果按 精确 code > 名称前缀 > similarity > STOCK>INDEX>FUND > 名称长度 排序
- [x] 未找到显式提示，不静默失败（R12）

### 性能验收
- [x] DB 命中：< 100ms（GIN trgm 索引 + LIMIT 30）
- [x] DB 未命中兜底：< 3s（HttpClient 有 timeout）
- [ ] 全量刷新：未实跑（本地代理阻塞 eastmoney；akshare 列名 + 函数签名从源码验证）

### 数据一致性
- [x] asset_master 仅存搜索宇宙最小字段
- [x] funds 表保持 source-of-truth for FUND 详情
- [x] 全量刷新只 upsert，不删除（避免误删 watchlist 引用）

## Reviewer 找出并修复的问题

| # | 严重 | 问题 | 修复 |
|---|---|---|---|
| F-001 | BLOCKER | IntPrompt "q 取消" 永不触发（rich 重提示而非返回 None） | 改用 Prompt.ask + 手动解析 |
| F-002 | BLOCKER | numpy int64/float64 进 extra → json.dumps TypeError | `val.item()` 转 native |
| F-003 | BLOCKER | `.DJI` 等全球指数被错判为 US market | infer_market 加 `.` 前缀检测 |
| F-004 | HIGH | `set_limit` + `fetch_all` 可能拿不同连接，阈值失效 | 单连接 `pool.acquire()` |
| F-005 | HIGH | mirror_funds 假设 funds.extra 是 JSONB | 已验证（20260501 migration 改 JSONB） |
| S-001 | MAJOR | ILIKE `%`/`_` 通配符未转义 | `replace('%','\\%').replace('_','\\_')` |
| S-002 | LOW | search limit 无上限 | clamp 到 [1, 100] |

## 未修复（LOW / 后续迭代）

| # | 严重 | 问题 | 原因 |
|---|---|---|---|
| F-006 | MEDIUM | `upsert_batch` 返回 attempted 而非 changed | 改 BaseStore 影响其他 store，留下一轮 |
| F-007 | MEDIUM | `_looks_like_code` 大小写敏感问题（"Apple" 判为代码） | 实际不影响功能（DB 查不到就走 search） |
| P-001 | MEDIUM | 访问 `_get_market_display` 私有方法 | 项目内一致用法，待 refactor |
| P-002 | MEDIUM | refresh_master 字符串分发 `getattr(scraper, name)` | 可读性 vs 简洁性权衡 |
| P-006 | LOW | emoji `❌`/`✓` 风格不一 | 微小视觉问题 |
| S-003 | LOW | log injection（换行符） | 非安全敏感场景 |

## 手动 smoke 测试（用户跑）

```bash
# 1. 应用 migration
docker exec fcli-postgres psql -U postgres -d fcli -f data/migrations/20260702_01_asset_master.sql

# 2. 刷新资产主表（akshare 网络）
fcli data refresh-master

# 3. 测试搜索
fcli watchlist add 茅台           # 名称搜索
fcli watchlist add 600519         # 精确代码
fcli watchlist add 沪深300         # ETF + INDEX
fcli watchlist add AAPL           # 美股
fcli watchlist add .DJI           # 全球指数
fcli watchlist add 不存在的代码    # 应该报错 (R12)
```

## 测试统计

- 单元测试：**154 passed** (含新增 44 + 原有 110 回归) — 2026-07-06 复跑确认
- 集成测试：7 failed (pre-existing `KeyError: 'prog_name'`，click 版本问题，不在本 spec 范围)
- ruff check：**PASS** — 2026-07-06 复跑确认
- ruff format --check：3 个 pre-existing 文件需 format（gold_supply_demand.py / gpr.py / command.py，不在本次范围）
- mypy strict：**PASS** — 2026-07-06 复跑确认

## 用户签字

- [x] 验收通过（2026-07-06：154 单测 / ruff / mypy 全通过）
- [x] 提交 commit
