# fin 信号表：涨跌红绿 + 降序 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `fin` 默认信号表按今日涨跌从高到低排，「涨跌」列红涨绿跌。

**Architecture:** 排序在数据层 `cli._build_signal_rows`（新增行与分支 `worktree-fin-local-cache` 的 d0ad6e6 逐字一致），着色在渲染层 `render.print_compact_signal_table`。`signal` 表共用行构造，所以同样降序，但不着色。

**Tech Stack:** Python 3.10+，Typer，Rich，pytest（asyncio_mode=auto），ruff，mypy。

**Spec:** `docs/superpowers/specs/2026-12-07-fin-signal-table-color-sort-design.md`

## Global Constraints

- `_build_signal_rows` 新增的 6 行必须与分支 `worktree-fin-local-cache`（提交 d0ad6e6）逐字一致，含注释和缩进。
- 不修改 `tests/test_cli.py`、`tests/unit/test_query_premium_ordering.py`、`tests/unit/test_watchlist_cmd.py`、`AGENTS.md`、`print_quote_table`。
- 不动 FileCache、行情源、`_query` 的数据更新逻辑。
- mypy：0 新增错误。基线 59 条（9494cf3）：cache 7、cli 18、http 4、logger 14、quotes 1、render 9、sources/etf88 2、watchlist 4。
- ruff：0 新增告警。基线 7 条：`cli.py` I001、`premium.py` F401、`render.py` I001 + F841×4。格式基线：`cli.py`、`premium.py` 本来就未格式化。
- 不对 `src/fcli/cli.py` 整体跑 `ruff format`：它会把 `_query` 里的 `print_info(...)` 三行并成一行，而分支把同样三行改成了别的调用，合并会冲突。
- 提交用 conventional commits；禁止 `--no-verify`；不 push；全部通过后 fast-forward 并入 `main`。

## Review Focus

1. 某一只抓不到行情（`change_pct` 为 None）：排最后，涨跌显示 `-`，不着色 → Task 1 `test_rows_sorted_by_change_desc_none_last_ties_keep_watchlist_order`（B、E），Task 2 `test_change_cell_red_up_green_down_white_flat_unstyled_without_quote`（N）。
2. 行情源全挂（全部无行情）：保持自选顺序，不崩 → Task 1 `test_rows_without_any_quote_keep_watchlist_order`。
3. 两只涨跌相同：保持自选顺序 → Task 1 `test_rows_sorted_by_change_desc_none_last_ties_keep_watchlist_order`（C、D）。
4. 平盘 0.00%：白色，不是红色 → Task 2 `test_change_cell_red_up_green_down_white_flat_unstyled_without_quote`（F）。
5. 输出进管道或文件（非终端）：不出现转义序列，涨跌文本照旧 → Task 2 `test_plain_output_has_no_ansi_and_keeps_change_text`。

---

### Task 1: 按今日涨跌降序

**Files:**
- Create: `tests/unit/test_compact_signal_table.py`
- Modify: `src/fcli/cli.py`（`_build_signal_rows`）

**Interfaces:**
- Consumes: `cli._build_signal_rows(assets: list[Asset], quotes: list[Quote], premium: dict[str, float], pct: dict[str, dict[str, float | None]], trends: dict[str, bool | None], valuations: dict[str, dict], cn10: dict | None) -> list[dict]`（签名不变）
- Produces: 每行多一个键 `"change_pct": float | None`（`quote.change_percent`，无行情为 `None`）；返回的列表按 `change_pct` 降序，`None` 排最后，相同值保持自选顺序。Task 2 的着色读这个键。

- [ ] **Step 1: Write the failing tests**

新建 `tests/unit/test_compact_signal_table.py`：

```python
"""默认信号表（fin）：按今日涨跌降序 + 涨跌红涨绿跌。"""

import fcli.cli as cli
from tests.unit.conftest import make_sample_fund, make_sample_quote


def _asset(code):
    return make_sample_fund(code, f"债{code}")


def _quote(code, change):
    return make_sample_quote(code, f"债{code}").model_copy(update={"change_percent": change})


def _rows(assets, quotes):
    return cli._build_signal_rows(assets, quotes, {}, {}, {}, {}, None)


def test_rows_sorted_by_change_desc_none_last_ties_keep_watchlist_order():
    """自选顺序 A..F：F=+1.2，C=D=+0.5，A=-2.5，B/E 无行情。"""
    quotes = [_quote("A", -2.5), _quote("C", 0.5), _quote("D", 0.5), _quote("F", 1.2)]

    rows = _rows([_asset(c) for c in "ABCDEF"], quotes)

    assert [r["code"] for r in rows] == ["F", "C", "D", "A", "B", "E"]
    assert [r["change_pct"] for r in rows] == [1.2, 0.5, 0.5, -2.5, None, None]


def test_rows_without_any_quote_keep_watchlist_order():
    """行情源全挂：全部无行情也应稳定输出自选顺序。"""
    rows = _rows([_asset(c) for c in "ABCDEF"], [])

    assert [r["code"] for r in rows] == list("ABCDEF")
    assert [r["change_pct"] for r in rows] == [None] * 6
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_compact_signal_table.py -q`
Expected: 2 failed — 第一条顺序仍是 A..F；第二条 `KeyError: 'change_pct'`。

- [ ] **Step 3: Implement（`src/fcli/cli.py`，`_build_signal_rows`）**

行字典里，`"trend": trend,` 之后加这一行：

```python
                "change_pct": quote.change_percent if quote else None,
```

行字典的 `)` 与 `return rows` 之间加这五行（与分支 d0ad6e6 逐字一致）：

```python
    # 按今日涨跌降序；没有行情的（None）排最后，涨跌相同保持自选顺序
    rows.sort(
        key=lambda r: (r["change_pct"] is not None, r["change_pct"] if r["change_pct"] is not None else float("-inf")),
        reverse=True,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/unit/test_compact_signal_table.py -q && python -m pytest tests/ -q && git merge-tree --write-tree HEAD worktree-fin-local-cache`
Expected: `2 passed`，然后 `111 passed`；`git merge-tree` 只输出一行 tree hash，退出码 0（这一步证明新增行与分支逐字一致）。

- [ ] **Step 5: Commit**

```bash
git add src/fcli/cli.py tests/unit/test_compact_signal_table.py
git commit -m "feat(v6): sort fin signal rows by today's change, desc"
```

---

### Task 2: 涨跌红涨绿跌

**Files:**
- Modify: `src/fcli/render.py`（`print_compact_signal_table`）
- Test: `tests/unit/test_compact_signal_table.py`（追加 4 个 import、1 个 helper、2 条用例）

**Interfaces:**
- Consumes: Task 1 产出的行键 `change_pct`。
- Produces: 涨跌单元格的文本——`change_pct` > 0 时是 `[bold red]{change}[/bold red]`，< 0 时是 `[bold green]{change}[/bold green]`，= 0 时是 `[white]{change}[/white]`；`change_pct` 缺失或为 `None` 时仍是原来的 `r.get("change", "-")`，不带标记。

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_compact_signal_table.py` 顶部 import 改成（ruff isort 顺序）：

```python
import re
from io import StringIO

from rich.console import Console

import fcli.cli as cli
from fcli import render
from tests.unit.conftest import make_sample_fund, make_sample_quote
```

`_rows` 之后加 helper：

```python
def _render(rows):
    """渲染简洁信号表，返回（终端原始输出, 带样式的导出文本）。"""
    buf = StringIO()
    test_console = Console(file=buf, record=True, force_terminal=False, width=200)
    orig = render.console
    render.console = test_console
    try:
        render.ConsolePresenter.print_compact_signal_table(rows)
    finally:
        render.console = orig
    return buf.getvalue(), test_console.export_text(styles=True)
```

文件末尾追加两条用例：

```python
def test_change_cell_red_up_green_down_white_flat_unstyled_without_quote():
    """自选顺序 U/D/F/N：U=+0.79，D=-0.64，F=0，N 无行情。"""
    quotes = [_quote("U", 0.79), _quote("D", -0.64), _quote("F", 0.0)]

    _raw, styled = _render(_rows([_asset(c) for c in "UDFN"], quotes))

    assert "\x1b[1;31m+0.79%\x1b[0m" in styled
    assert "\x1b[37m+0.00%\x1b[0m" in styled
    assert "\x1b[1;32m-0.64%\x1b[0m" in styled
    assert not re.search(r"\x1b\[[0-9;]*m-\x1b\[0m", styled)  # 无行情的 `-` 不着色


def test_plain_output_has_no_ansi_and_keeps_change_text():
    """输出进管道或文件（非终端）：没有转义序列，涨跌文本照旧。"""
    quotes = [_quote("U", 0.79), _quote("D", -0.64)]

    raw, _styled = _render(_rows([_asset("U"), _asset("D")], quotes))

    assert "\x1b" not in raw
    assert "+0.79%" in raw and "-0.64%" in raw
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/unit/test_compact_signal_table.py -q`
Expected: 1 failed, 3 passed — 失败的是着色用例（输出里找不到 `\x1b[1;31m+0.79%`）。非终端那条现在就过：它守的是现有行为，防止实现里写死转义序列。

- [ ] **Step 3: Implement（`src/fcli/render.py`，`print_compact_signal_table`）**

在 `for i, r in enumerate(rows, 1):` 循环里、`table.add_row(...)` 之前取 `change_pct = r.get("change_pct")`；它不是 `None` 时把 `r.get("change", "-")` 包成 Interfaces 里对应的标记文本，是 `None` 或键不存在时保持原文本。`table.add_row` 的第 5 个参数改用这个文本，其余参数不动。

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/unit/test_compact_signal_table.py -q && python -m pytest tests/ -q`
Expected: `4 passed`，然后 `113 passed`。

- [ ] **Step 5: 全量验收**

新测试文件干净：

```bash
ruff check tests/unit/test_compact_signal_table.py && ruff format --check tests/unit/test_compact_signal_table.py
```
Expected: 无输出，退出码 0。

ruff 没有新增（RTK 会压缩输出，走 `rtk proxy` 取原始结果）：

```bash
rtk proxy ruff check --no-fix src/fcli tests --output-format concise | grep -E '^(src|tests)/' | sed -E 's/:[0-9]+:[0-9]+:/:/' | sort | uniq -c
rtk proxy ruff format --check src/fcli tests | grep 'Would reformat'
```
Expected: 第一条仍是基线 7 条（`cli.py` I001；`premium.py` F401；`render.py` I001 + F841×4）；第二条仍是 `src/fcli/cli.py`、`src/fcli/premium.py` 两个文件。

mypy 没有新增：

```bash
rtk proxy mypy --no-error-summary --no-pretty | grep -E ': error:' | cut -d: -f1 | sort | uniq -c
```
Expected: 仍是基线 59 条，分布同 Global Constraints（cli 18、render 9、cache 7、http 4、logger 14、quotes 1、sources/etf88 2、watchlist 4）。

与分支合并无冲突：重跑 Task 1 Step 4 的 `git merge-tree --write-tree HEAD worktree-fin-local-cache`，仍只输出一行 tree hash。

真实输出：在伪终端里跑一次 `script -q /dev/null fcli`，表格按涨跌从高到低，涨跌列带 `\x1b[1;31m`（涨）/ `\x1b[1;32m`（跌）。

- [ ] **Step 6: Commit**

```bash
git add src/fcli/render.py tests/unit/test_compact_signal_table.py
git commit -m "feat(v6): color fin signal table change red/green"
```

---

## 收尾

- 代码审查按所选的执行方式进行。
- 并入 main（spec §3.5）：`git switch main && git merge --ff-only feat/signal-table-color-sort`；不 push。
