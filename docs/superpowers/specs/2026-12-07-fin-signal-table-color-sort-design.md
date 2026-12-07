# fin 默认信号表：涨跌红绿 + 涨跌降序 设计

**日期**: 2026-12-07
**状态**: 已确认（2026-12-07）
**规模**: 小改动（`cli.py` 加 6 行、`render.py` 改一处；新增 1 个测试文件）

## 1. 背景与目标

`fin`（`fcli` 默认命令）的信号表按自选顺序列出，「涨跌」列是纯文本，一眼看不出今天谁涨谁跌、谁涨得最多。

### 目标

1. 「涨跌」列红涨绿跌。
2. 整表按今日涨跌从高到低排，没行情的排最后。

### 约束（决定做法的事实）

- 涨跌降序已经实现，但在未合并的分支 `worktree-fin-local-cache`（提交 d0ad6e6，`_build_signal_rows`）里。已安装的 `fcli` 是主目录 main 的 editable 安装，所以看不到。
- 那个分支没动 `render.py`。
- 那个分支改了 `tests/test_cli.py`、`tests/unit/test_query_premium_ordering.py`、`tests/unit/test_watchlist_cmd.py`，以及 `AGENTS.md` 里描述默认命令的那一行。

### 非目标

- `signal` 表的着色（它没有涨跌列，只跟着排序）。
- `print_quote_table`（旧行情表，已无命令调用）。
- `AGENTS.md`（分支改了同一行，且那一行已写"按今日涨幅降序"）。

### 反目标

- 让 `_build_signal_rows` 与分支长得不一样，将来合并冲突。
- 往分支改过的三个测试文件里加用例。

## 2. 方案

### 2.1 降序怎么进 main（用户选）

| 方案 | 权衡 |
|---|---|
| **A. 把分支的排序 6 行原样搬到 main（已选）** | `fin` 马上生效；两边一字不差，合并无冲突；`fcli signal` 也跟着降序（分支的设计本就如此） |
| B. 先合并整个分支，再加红绿 | 不用搬代码，但要把本地缓存功能一起合进来 |

### 2.2 红绿怎么实现

| 方案 | 权衡 |
|---|---|
| **A. 着色放渲染层（已选）** | `print_compact_signal_table` 按每行的数值 `change_pct` 包上颜色标记，和「建议」列、其它表一致；`render.py` 与分支互不相干 |
| B. 行构造时直接写带颜色的字符串 | 渲染逻辑混进数据层；`_build_signal_rows` 与分支不一致，合并会冲突 |
| C. 抽公共的涨跌配色函数 | 唯一能复用的 `print_quote_table` 已无人调用，不该顺手动它 |

## 3. 设计

### 3.1 排序（`src/fcli/cli.py`）

`_build_signal_rows` 末尾原样照搬分支 d0ad6e6 的 6 行：每行带数值 `change_pct`（`quote.change_percent`，无行情为 `None`）；按它降序；`None` 排最后；涨跌相同保持自选顺序。`#` 列因此是名次，不再是自选位置。

### 3.2 着色（`src/fcli/render.py`）

`print_compact_signal_table` 的涨跌单元格：

- `change_pct` > 0 → `bold red`
- `change_pct` < 0 → `bold green`
- `change_pct` = 0 → `white`
- 没有行情 → 仍是 `-`，不着色

### 3.3 测试

新建 `tests/unit/test_compact_signal_table.py`：

1. 排序：降序、无行情垫底、同值保持自选顺序。
2. 着色：涨红、跌绿、平白、无行情不着色（断言 ANSI 输出）。

### 3.4 验收

- 全量测试通过（基线 109 条全过，新增 4 条）。
- ruff、mypy 不新增问题。基线（9494cf3）本来不干净：ruff 7 条告警（`cli.py` I001、`premium.py` F401、`render.py` I001 + F841×4），`cli.py` 和 `premium.py` 未格式化，mypy 59 条错误。这次不修它们，原因见 3.5。
- `git merge-tree --write-tree` 预演与 `worktree-fin-local-cache` 合并，无冲突；`_build_signal_rows` 与分支逐字一致。
- `fin` 实际输出与确认过的样例一致。

### 3.5 落地

在新分支上实现，完成后 fast-forward 并入 main；不 push。

基线上已有的 ruff/mypy 问题这次不顺手修：对 `cli.py` 整体跑 `ruff format` 会把 `_query` 里的 `print_info(...)` 三行并成一行，而分支把同样三行改成了别的调用，合并会冲突。分支已经带着 `cli.py` 的格式化和 import 排序，合并后那些问题自然消失。

### 3.6 已知尾巴

分支的 `tests/unit/test_sync_gate.py::test_build_signal_rows_sorts_desc_none_last_stable` 与新测试重复，合并分支时删掉那条。

## 4. 设计者的判断（可改）

- 平盘按原值判断（`change_pct == 0` 才算平盘），不做四舍五入后再判断：与 `print_quote_table` 的既有规矩一致；现有行情源里只有东财实时价带超过两位小数的涨跌，ETF 价格量级下最小非零变动也不低于 0.01%。
- `None`（无行情）的单元格不着色，保持原样 `-`。
- 基线上已有的 ruff/mypy 问题不修（见 3.5）。合并分支后仍然留着的是：`render.py` 的 I001 + F841×4（都在没人调用的 `print_quote_table` 里）、`premium.py` 的 F401 和未格式化。要不要单独清一次，由用户定。

## 5. 留给实现者

- 测试的具体写法与 fixture。
- 提交拆分。
