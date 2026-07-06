# Spec: 资产统一模糊搜索重构

**Date**: 2026-07-02
**Type**: Refactor + New Feature
**Risk**: Medium（涉及新表 + watchlist UX 变更 + 多数据源）

## 1. 现状

- **基金**：已有 `FundService.search()` + `funds` 表 + DB 模糊搜索（按 name/code ILIKE）。
- **股票（A股/港股/美股）**：**完全没有搜索功能**。`watchlist add` 必须提供准确代码。
- **市场指数**（000300.IX / .DJI 这类）：未落库，无搜索。
- **基金型指数**（ETF 如 510300）：已在 `funds` 表（fund_type=INDEX/ETF）。
- **触发点**：用户无法用名称（如「茅台」「沪深300」）加自选；`add 600519` 也只能直添加，错误代码会静默失败。

## 2. 目标（用户签字确认）

1. **统一搜索**：按 name + code 模糊匹配，一次返回 `STOCK / FUND / INDEX` 全部结果。
2. **落库**：搜索宇宙（asset_master）持久化到 DB。
3. **优先 DB → 增量更新**：DB 命中直接返回；DB 未命中触发兜底（eastmoney suggest），结果回写 DB。
4. **Watchlist UX 重构**：
   - `add <模糊名>`：搜索 → 多结果时让用户选 → 单结果直添加。
   - `add <代码>`：先查 DB / watchlist；未命中触发搜索源回查再添加。

## 3. 用户决策（已确认）

| 维度 | 决策 |
|---|---|
| 数据源 | akshare 全量 + eastmoney suggest 兜底 |
| DB schema | 新建统一 `asset_master` 表（搜索宇宙） |
| CLI 入口 | watchlist add 支持模糊搜索 + 单代码未命中回查搜索源 |
| 指数口径 | 基金型指数（funds）+ 市场指数（asset_master）两类都返回 |

## 4. 非目标

- 不改动 `funds` 表结构 / 不迁移 funds 数据（funds 保留 fund-specific 详情）。
- 不重写现有 `FundService.search()`（保留作为 fund-only 内部搜索；统一搜索走新 service）。
- 不引入新依赖（akshare / eastmoney 已在用）。
- 不做实时行情搜索（搜索的是「资产宇宙」静态列表，不是实时报价）。

## 5. 验收标准

### 功能验收
- [ ] `fcli watchlist add 茅台` → 列出含「茅台」的股票/基金/指数 → 用户选 → 落 watchlist。
- [ ] `fcli watchlist add 600519` → DB 命中直接添加；DB 未命中触发搜索源回查 → 添加。
- [ ] `fcli watchlist add 沪深300` → 同时返回 510300（ETF，from funds）+ 000300（市场指数，from asset_master）。
- [ ] `fcli watchlist add AAPL` → 美股结果。
- [ ] 搜索结果按相关性排序（精确代码 > 名称前缀 > 名称包含；同类内按名称长度）。
- [ ] 搜索无结果时显式提示，不静默失败（R12）。

### 性能验收
- [ ] DB 命中：< 100ms（单次 ILIKE 查询 + LIMIT 30）。
- [ ] DB 未命中兜底：< 3s（eastmoney suggest 单次 HTTP + 批量 upsert）。
- [ ] 全量刷新（akshare）：A股 ~5000 条 < 60s；港股 ~3000 条 < 60s；美股 ~8000 条 < 120s。

### 数据一致性
- [ ] asset_master 仅存「搜索宇宙」最小字段（code/name/type/market/extra/source/updated_at）。
- [ ] funds 表保持 source-of-truth for FUND 详情；asset_master 中 FUND 行仅作 search 索引镜像。
- [ ] 全量刷新时不删除存量行（避免误删 watchlist 引用）；只 upsert。

## 6. 范围外（不在本次重构）

- 模糊搜索的 pinyin / 简码（如「gzmt」→「贵州茅台」）— 留 v2。
- 搜索结果含实时行情（合并 quote 数据）— 留 v2。
- 删除/重命名资产时的级联清理 — 留 v2。

## 7. 风险

| 风险 | 缓解 |
|---|---|
| akshare 全量列表 API 不稳 | 单市场失败不阻塞其他；失败显性化（R12），记录失败市场，下次 refresh 重试 |
| eastmoney suggest 接口变更 | 失败时 fallback 到 akshare 全量 name 过滤（已落库的话） |
| asset_master 与 funds 数据漂移 | 提供 `fcli data sync-master` 命令，根据 funds 表批量同步 FUND 镜像 |
| code 在不同市场重复（如 000001 = 平安银行 / 也可能是指数） | 主键 `(code, market, asset_type)` 三元组，避免冲突 |
| watchlist add UX 改动影响现有用户 | 保持 `add <代码>` 直添加行为不变（DB 命中时）；只在未命中时触发搜索 |

## 8. Phase 路由决策

- Phase 0.5（复用）：跳过（无外部库复用决策，纯内部重构）
- Phase 0.6（bug）：不适用
- Phase 2.5（prototype）：跳过（设计明确，无需 throwaway 验证）
- Phase 3（设计）：**走**（跨模块 + 新表 + ≥5 文件，复杂度达阈值）
- Phase 4.5（delivery check）：**走**
- Phase 7（archive）：跳过（用户可选）

## 用户签字

- [ ] spec.md 确认无误
