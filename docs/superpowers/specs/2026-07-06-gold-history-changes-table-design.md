# Spec: gold history 改造为多国储备变动汇总表

**Date**: 2026-07-06
**Type**: Refactor + Behavior Change
**Risk**: Low（命令行为变更 + 死代码清理；不动 DB schema / 不引入新依赖）

## 1. 现状

`fcli gold history <country> -m <months>` 当前只接受**单个国家**参数，渲染单国时序表（日期 / 储备量 / 环比变动）。用户反馈：「给出的表结构无法查看每个国家黄金走势」。

代码探索发现：
- 现有 `gold history` 仅被 CLI 内部 `_history` 调用，**无外部依赖**（不在 watchlist / 其他业务路径）。
- 后端能力已具备但**未接入**：
  - `GoldReserveStore.get_top_countries_history(top_n, months)` 取 Top N 国家时序
  - `GoldReserveService.get_top_trend_data(top_n, months)` 包装 store（in_degree=0，死代码）
  - `GoldPresenter.print_gold_trend_chart(trend_data)` plotext 折线图渲染（in_degree=0，死代码）
- 现有 `fcli gold` 默认命令的 Top 20 表已有「同比 / 年初至今 / 月趋势 / R²」4 个变动列，但聚焦头部静态视图，不能回答「谁在增持/减持」。

## 2. 目标（用户已签字确认）

1. 改造 `fcli gold history` 命令：去掉 `<country>` 参数 + `-m` 选项，改为「全部国家 1/3/6/12 月变动汇总表」。
2. 表格列：排名 / 国家 / 当前储备 / 数据日期 / 1月变动 / 3月变动 / 6月变动 / 12月变动。
3. 每个变动列**合并显示**绝对值 + 百分比（例：`+12.3 (+0.50%)`），增持红色 / 减持绿色。
4. 默认按 **12 月绝对变动降序**排序（增持多的在前，缺失排末尾）。
5. 显示**全部有数据的国家**（90+ 国）。

## 3. 用户决策（已确认）

| 维度 | 决策 |
|---|---|
| 展示形态 | 变动汇总表（行=国家，列=区间统计） |
| 国家范围 | 全部有数据的国家 |
| 显示控制 | 全部展示，按 12 月绝对变动降序 |
| 区间列 | 1/3/6/12 月变动，每列合并绝对值+百分比 |
| 命令形态 | 替换现有 `gold history`（移除单国参数） |
| 实现方案 | 方案 B：service 层算变动（不动 store SQL 模式） |

## 4. 非目标

- **不动** DB schema（沿用 `gold_reserves` 表）。
- **不引入** 窗口函数 / CTE 等 DB-specific SQL（保持 store 层简单查询惯例）。
- **不重写** 现有 `fcli gold` 默认命令（Top 20 表保留）。
- **不清理** `get_top_trend_data` / `print_gold_trend_chart`（留下一轮，本 spec 仅激活/保留）。
- **不支持** 用户指定国家子集（如 `gold history CHN USA`）—— YAGNI，需要时再加。

## 5. 验收标准

### 功能验收
- [ ] `fcli gold history` 显示全部国家（90+ 行）变动汇总表。
- [ ] 每行包含 4 个区间变动，格式 `+12.3 (+0.50%)`，缺失显示 `-`。
- [ ] 默认按 12 月绝对变动降序排列。
- [ ] 增持（正数）红色 / 减持（负数）绿色 / 零变动白色 / 缺失灰色。
- [ ] DB 未启用或数据为空时显式提示「暂无变动数据」（R12）。

### 性能验收
- [ ] 单次命令 < 500ms（90 国 × 13 月 ≈ 1170 行，单次 SQL + Python 遍历 < 10ms）。

### 数据一致性
- [ ] 区间变动基于 `report_date` 月份差计算（不是精确 30/90/180 天）。
- [ ] 排序稳定：12 月变动相同时按 `country_code` 字典序升序兜底。

## 6. 架构设计

### 数据流
```
fcli/commands/gold.py::_history
    ↓
GoldReserveService.get_changes_summary()
    ↓ 调用
GoldReserveStore.get_top_countries_history(top_n=None, months=13)
    ↓ 返回 dict[country_code → list[{date, amount, country_name}]]
Service 遍历计算 1/3/6/12 月变动 + 排序
    ↓ 返回 list[CountryChange]
GoldPresenter.print_gold_changes_table(changes)
```

### 改动文件清单

**修改（4 个）**：
- `fcli/core/stores/gold.py` — `get_top_countries_history` 加 `top_n=None` 分支
- `fcli/core/models/gold.py` — 新增 `ChangeValue` / `CountryChange` Pydantic models
- `fcli/services/gold_reserve_service.py` — 新增 `get_changes_summary()` 方法
- `fcli/commands/gold.py` — 改造 `history` 命令（去参数 + 调新 service 方法）

**修改（presenter）**：
- `fcli/utils/gold_presenter.py` — 新增 `print_gold_changes_table` + `_format_change_cell`；删除 `print_gold_history`

**新增（测试）**：
- `tests/unit/test_gold_changes.py` — 6-8 个 case 覆盖 service 计算 + presenter 渲染 + CLI smoke

## 7. 详细设计

### 7.1 Store 层改造

`GoldReserveStore.get_top_countries_history` 加 `top_n: int | None = 5`：
- `top_n=None` → 返回全部国家（按 `gold_tonnes` 降序）
- `top_n=int` → 沿用现有 Top N 行为（向后兼容）

Service 调用：`months=13`（覆盖 1/3/6/12 月窗口 + 当前月）。

### 7.2 Models

```python
# fcli/core/models/gold.py
from pydantic import BaseModel, Field

class ChangeValue(BaseModel):
    absolute: float = Field(description="绝对变动（吨）")
    percent: float = Field(description="百分比变动（0.005 = 0.5%）")

class CountryChange(BaseModel):
    country_code: str
    country_name: str
    current_amount: float = Field(description="当前储备量（吨）")
    current_date: str
    change_1m: ChangeValue | None = Field(default=None, description="1月变动；None=数据不足")
    change_3m: ChangeValue | None = None
    change_6m: ChangeValue | None = None
    change_12m: ChangeValue | None = None
```

### 7.3 Service 层

```python
async def get_changes_summary(
    self,
    horizons: tuple[int, ...] = (1, 3, 6, 12),
) -> list[CountryChange]:
    """取所有国家 1/3/6/12 月区间储备变动，按 12m 绝对变动降序返回。"""
    data = await self._gold_reserve_store.get_top_countries_history(
        top_n=None, months=max(horizons) + 1,
    )

    changes: list[CountryChange] = []
    for code, points in data.items():
        if not points:
            continue
        current = points[-1]
        change_fields: dict[str, ChangeValue | None] = {}
        for h in horizons:
            idx = len(points) - 1 - h
            if idx < 0 or points[idx]["amount"] == 0:
                change_fields[f"change_{h}m"] = None
            else:
                prev = points[idx]
                diff = current["amount"] - prev["amount"]
                pct = diff / prev["amount"]
                change_fields[f"change_{h}m"] = ChangeValue(absolute=diff, percent=pct)
        changes.append(CountryChange(
            country_code=code,
            country_name=current.get("country_name", code),
            current_amount=current["amount"],
            current_date=current["date"],
            **change_fields,
        ))

    # 排序：12m 绝对变动降序（缺失视为 -∞）；同值按 country_code 字典序升序兜底
    # 利用 Python sort 稳定性：先按次键升序，再按主键降序
    changes.sort(key=lambda c: c.country_code)
    changes.sort(
        key=lambda c: c.change_12m.absolute if c.change_12m else float("-inf"),
        reverse=True,
    )
    return changes
```

### 7.4 Presenter

```python
@staticmethod
def print_gold_changes_table(changes: list[CountryChange]) -> None:
    if not changes:
        GoldPresenter.print_warning("暂无变动数据，请先 fcli gold -u 更新")
        return

    table = Table(box=box.SIMPLE, header_style="bold yellow",
                  title="全球央行黄金储备变动汇总（按 12月绝对变动降序）")
    table.add_column("排名", justify="center", style="dim", width=4)
    table.add_column("国家/组织", justify="left", width=18)
    table.add_column("当前储备(吨)", justify="right", style="bold", width=12)
    table.add_column("数据日期", justify="center", style="dim", width=10)
    table.add_column("1月变动", justify="right", width=16)
    table.add_column("3月变动", justify="right", width=16)
    table.add_column("6月变动", justify="right", width=16)
    table.add_column("12月变动", justify="right", style="bold cyan", width=16)

    for i, c in enumerate(changes, 1):
        table.add_row(
            str(i),
            c.country_name,
            f"{c.current_amount:.1f}",
            c.current_date,
            GoldPresenter._format_change_cell(c.change_1m),
            GoldPresenter._format_change_cell(c.change_3m),
            GoldPresenter._format_change_cell(c.change_6m),
            GoldPresenter._format_change_cell(c.change_12m),
        )
    console.print(table)

@staticmethod
def _format_change_cell(change: ChangeValue | None) -> str:
    if change is None:
        return "[dim]-[/dim]"
    style = "bold red" if change.absolute > 0 else (
        "bold green" if change.absolute < 0 else "white")
    sign = "+" if change.absolute >= 0 else ""
    return (f"[{style}]{sign}{change.absolute:.1f} "
            f"({sign}{change.percent*100:.2f}%)[/{style}]")
```

**删除**：`GoldPresenter.print_gold_history`（无人调用）。

### 7.5 CLI 命令

```python
@app.command()
def history():
    """黄金储备变动汇总（所有国家 1/3/6/12 月变动，按 12 月变动降序）。

    替代旧版单国时序表。如需 Top 20 静态视图，请用 `fcli gold` 默认命令。
    """
    run_command(_history(), "获取变动汇总失败")


async def _history() -> None:
    async with container.session():
        with ConsolePresenter.status("获取储备变动汇总..."):
            changes = await container.gold_reserve_service.get_changes_summary()
        if not changes:
            ConsolePresenter.print_warning("暂无变动数据，请先 fcli gold -u 更新")
            return
        ConsolePresenter.print_gold_changes_table(changes)
```

## 8. 错误处理

| 场景 | 行为 |
|---|---|
| DB 未启用 | store 返回 `{}` → service 返回 `[]` → CLI 提示「暂无变动数据，请先 fcli gold -u 更新」 |
| 某国时序不足（如新加入国家只有 3 月数据） | 对应区间（6m/12m）为 `None` → 渲染灰色 `-` |
| 之前月份 `amount=0`（除零） | 对应区间为 `None`（避免 NaN） |
| 全空（无任何国家数据） | CLI 警告 + 退出 |

## 9. 测试计划

`tests/unit/test_gold_changes.py`（新增）：

1. `test_get_changes_summary_empty` — store 返回 `{}` → service 返回 `[]`
2. `test_get_changes_summary_full` — 3 国完整 13 月数据 → 验证 1/3/6/12 月计算 + 排序
3. `test_get_changes_summary_short_history` — 某国只有 5 月数据 → 6m/12m 为 `None`
4. `test_get_changes_summary_zero_prev_amount` — 前月 amount=0 → 该区间为 `None`（除零保护）
5. `test_changes_sort_key` — 12m 绝对变动相同时按 `country_code` 字典序兜底
6. `test_format_change_cell_none` — `None` → `[dim]-[/dim]`
7. `test_format_change_cell_positive_negative_zero` — 红/绿/白三色样式
8. `test_history_command_renders_table` — CLI smoke：mock service 返回非空 → 调用 presenter

## 10. 风险与权衡

| 风险 | 缓解 |
|---|---|
| 90+ 行表格一屏看不完 | 用户已确认接受（按 12m 变动降序，重点信息在前） |
| 某国 12m 数据缺失 → 排末尾看不见 | 排序键缺失视为 -∞（明确放末尾）；用户可加 `--asc` 选项（**留 v2**，YAGNI） |
| 替换 `gold history` 影响现有用户习惯 | docstring 提示「Top 20 静态视图用 `fcli gold`」 |
| `print_gold_history` 删除后老脚本依赖断裂 | 探索确认无外部依赖；breaking change 在 commit message 标注 |

## 11. Phase 路由决策

- Phase 0.5（复用）：跳过（无外部库复用）
- Phase 0.6（bug）：不适用
- Phase 2.5（prototype）：跳过（设计明确）
- Phase 3（设计）：本 spec 即设计输出
- Phase 4.5（delivery check）：走（按项目惯例）
- Phase 7（archive）：跳过（用户可选）

## 用户签字

- [x] spec.md 确认无误（2026-07-06）
