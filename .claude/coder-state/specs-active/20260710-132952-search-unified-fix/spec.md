# Spec: 搜索功能统一修复

**Date**: 2026-07-10
**Slug**: search-unified-fix
**Type**: Bug Fix + Feature（搜索入口统一）
**State**: 已确认（方案 B，用户签字）

## 背景 / 问题

用户报告「基金、指数、股票查询搜索功能」坏了。systematic-debugging 排查发现 5 个根因：

1. **`refresh-master -m cn` 必崩**（确定 bug）：`fcli/commands/data.py:45` 的 `Market(m)` 不归一化大小写，而 help 示例写的是小写 `cn`，照抄即 `ValueError: 'cn' is not a valid Market`（违反 R12）。
2. **底表数据缺失**（根因 1 后果）：全量刷新从未跑通 → `asset_master` 仅 61 行（几乎全是 suggest 回写）、`funds` 仅 2 行，所有搜索退化成每次联网 suggest。
3. **无独立搜索入口**：统一搜索 `AssetSearchService.search` 只藏在 `watchlist add`（语义=加自选）里。
4. **market search 能力错配**：只查 `funds` 表，搜股票/指数必然「未找到」。
5. funds 详情字段空（`market update` 未跑）。

## 目标（用户确认方案 B）

- 修复 refresh-master bug，跑通全量刷新填数据。
- 新增顶层 `fcli search` 统一搜索命令（股票/基金/指数）。
- 改造 `fcli market search` 也走统一搜索；两入口共享同一 service，实现零代码重复。

## 设计（Phase 4 执行项）

1. **修 refresh-master bug**：`fcli/commands/data.py` 提取 `_parse_markets(raw) -> list[Market] | None`，大小写归一化 + 非法值抛 `typer.BadParameter`（R12）。测试 `tests/unit/test_data_cmd.py`。
2. **新增 `fcli search`**：`fcli/commands/search.py`，调 `container.asset_search_service.search`，统一表输出，注册到 `fcli/main.py`。测试 `tests/unit/test_search_cmd.py`。
3. **改造 `market search`**：`fcli/commands/market.py` 的 search 调用从 `fund_service.search` → `asset_search_service.search`。更新 `tests/unit/test_market_cmd.py`。
4. **跑数据**：`fcli data refresh-master` 全量，`asset_master` 61 → 1.5 万+。

### 破坏性变化（用户已接受）
- `market search` 不再显示基金规模/管理费列（funds 仅 2 行、原本也都是 `-`）；基金详情改由 `fcli market detail <code>` 查。

## 验证
- `fcli search 茅台` / `沪深300` / `600519` / `AAPL` 均有结果。
- `fcli market search 600519` 不再「未找到」。
- `fcli data refresh-master -m cn` 正常运行；`asset_master` 61 → 1.5 万+。
- `ruff check fcli` / `mypy fcli` / `pytest` 全过。

## 非目标
- funds 详情数据全量刷新（`market update`）。
- 拼音/简码搜索（v2）。
- 搜索结果合并实时行情（v2）。

## Phase 路由
- 跳过 Phase 0.5 / 0.6 / 2.5 / 3：诊断已由 systematic-debugging 完成、设计已由 brainstorming 确认。
- **Phase 4：执行（本次）**。
- Phase 4.5 / 5：验证。
- Phase 7：归档。
