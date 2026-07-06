# gold history 改造为多国储备变动汇总表 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `fcli gold history` 从单国时序表改造为「全部国家 × 1/3/6/12 月变动」汇总表（按 12 月绝对变动降序）。

**Architecture:** 沿用项目分层 CLI → Service → Store。Store 层加 `top_n=None` 分支取全部国家时序；Service 层遍历计算 1/3/6/12 月变动 + 排序；Presenter 层渲染合并列（绝对值+百分比）；CLI 改造 `history` 命令为无参数调用。

**Tech Stack:** Python 3.10+ / Typer / Pydantic v2 / asyncpg / rich Table / pytest-asyncio

## Global Constraints

- Python 3.10+，所有新函数必须 `async def` + 完整类型注解（CLAUDE.md 强制 mypy strict）
- Pydantic v2 模型用 `BaseModel` + `Field(default=..., description="...")`
- ruff 行宽 120，规则：E/W/F/I/B/C4/UP
- 中文 docstring
- 不引入新依赖
- 不动 DB schema（沿用 `gold_reserves` 表）
- 不引入 SQL 窗口函数（保持 store 层简单查询惯例）
- 颜色规则：增持红 / 减持绿 / 零白 / 缺失灰

参考 spec：`docs/superpowers/specs/2026-07-06-gold-history-changes-table-design.md`

---

## Task 1: Pydantic Models (ChangeValue, CountryChange)

**Files:**
- Modify: `fcli/core/models/gold.py` (文件末尾追加)
- Test: `tests/unit/test_gold_models.py` (新建)

**Interfaces:**
- Consumes: 无
- Produces:
  - `ChangeValue(BaseModel)` — `absolute: float`, `percent: float`
  - `CountryChange(BaseModel)` — `country_code: str`, `country_name: str`, `current_amount: float`, `current_date: str`, `change_1m/change_3m/change_6m/change_12m: ChangeValue | None`

- [ ] **Step 1: Write the failing test**

创建 `tests/unit/test_gold_models.py`：

```python
"""Unit tests for new gold change models."""

import pytest
from pydantic import ValidationError

from fcli.core.models.gold import ChangeValue, CountryChange


class TestChangeValue:
    def test_positive_change(self):
        cv = ChangeValue(absolute=12.3, percent=0.005)
        assert cv.absolute == 12.3
        assert cv.percent == 0.005

    def test_negative_change(self):
        cv = ChangeValue(absolute=-5.0, percent=-0.002)
        assert cv.absolute == -5.0
        assert cv.percent == -0.002

    def test_zero_change(self):
        cv = ChangeValue(absolute=0.0, percent=0.0)
        assert cv.absolute == 0.0

    def test_missing_field_raises(self):
        with pytest.raises(ValidationError):
            ChangeValue(absolute=1.0)  # type: ignore[call-arg]


class TestCountryChange:
    def test_full_changes(self):
        cc = CountryChange(
            country_code="USA",
            country_name="United States",
            current_amount=8133.5,
            current_date="2025-06",
            change_1m=ChangeValue(absolute=0.0, percent=0.0),
            change_3m=ChangeValue(absolute=1.2, percent=0.0001),
            change_6m=ChangeValue(absolute=-2.3, percent=-0.0003),
            change_12m=ChangeValue(absolute=5.0, percent=0.0006),
        )
        assert cc.country_code == "USA"
        assert cc.change_12m is not None
        assert cc.change_12m.absolute == 5.0

    def test_missing_changes_default_none(self):
        cc = CountryChange(
            country_code="ABC",
            country_name="Country ABC",
            current_amount=100.0,
            current_date="2025-06",
        )
        assert cc.change_1m is None
        assert cc.change_3m is None
        assert cc.change_6m is None
        assert cc.change_12m is None

    def test_partial_changes(self):
        cc = CountryChange(
            country_code="XYZ",
            country_name="Country XYZ",
            current_amount=50.0,
            current_date="2025-06",
            change_1m=ChangeValue(absolute=1.0, percent=0.02),
        )
        assert cc.change_1m is not None
        assert cc.change_12m is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_gold_models.py -v`
Expected: FAIL with `ImportError: cannot import name 'ChangeValue' from 'fcli.core.models.gold'`

- [ ] **Step 3: Write minimal implementation**

在 `fcli/core/models/gold.py` 末尾追加：

```python
class ChangeValue(BaseModel):
    """单区间变动值。"""

    absolute: float = Field(description="绝对变动（吨）")
    percent: float = Field(description="百分比变动（0.005 表示 0.5%）")


class CountryChange(BaseModel):
    """国家黄金储备变动汇总行。"""

    country_code: str = Field(description="ISO 国家代码")
    country_name: str = Field(description="国家/组织中文名")
    current_amount: float = Field(description="当前储备量（吨）")
    current_date: str = Field(description="当前数据月份 YYYY-MM")
    change_1m: ChangeValue | None = Field(default=None, description="1月变动；None=数据不足")
    change_3m: ChangeValue | None = Field(default=None, description="3月变动；None=数据不足")
    change_6m: ChangeValue | None = Field(default=None, description="6月变动；None=数据不足")
    change_12m: ChangeValue | None = Field(default=None, description="12月变动；None=数据不足")
```

（如 `Field` 未导入，顶部追加 `from pydantic import BaseModel, ConfigDict, Field`）

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_gold_models.py -v`
Expected: PASS（7 个 case 全过）

- [ ] **Step 5: Commit**

```bash
git add fcli/core/models/gold.py tests/unit/test_gold_models.py
git commit -m "feat(gold): 新增 ChangeValue/CountryChange Pydantic 模型"
```

---

## Task 2: Store 层支持 top_n=None

**Files:**
- Modify: `fcli/core/stores/gold.py:218` (`get_top_countries_history` 方法)
- Test: `tests/unit/test_gold_store_topn_none.py` (新建)

**Interfaces:**
- Consumes: 无
- Produces: 改造后的 `GoldReserveStore.get_top_countries_history(top_n: int | None = 5, months: int = 36) -> dict[str, list[dict]]`
  - `top_n=None` → 返回全部国家
  - `top_n=int` → 沿用现有 Top N 行为（向后兼容）

- [ ] **Step 1: Write the failing test**

创建 `tests/unit/test_gold_store_topn_none.py`：

```python
"""Unit tests for get_top_countries_history top_n=None branch."""

from unittest.mock import AsyncMock, patch

import pytest

from fcli.core.stores.gold import GoldReserveStore


@pytest.mark.asyncio
class TestGetTopCountriesHistoryTopNNone:
    """top_n=None 应返回全部国家，top_n=int 沿用切片行为。"""

    async def test_top_n_none_returns_all_countries(self):
        store = GoldReserveStore()
        latest_rows = [
            {"country_code": "USA", "country_name": "United States", "gold_tonnes": 8133.5},
            {"country_code": "CHN", "country_name": "China", "gold_tonnes": 2264.3},
            {"country_code": "DEU", "country_name": "Germany", "gold_tonnes": 3352.0},
        ]
        history_rows: list[dict] = []

        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = True
            mock_db.fetch_all = AsyncMock(side_effect=[latest_rows, history_rows])
            result = await store.get_top_countries_history(top_n=None, months=13)

        assert set(result.keys()) == {"USA", "CHN", "DEU"}

    async def test_top_n_int_slices_top_n(self):
        store = GoldReserveStore()
        latest_rows = [
            {"country_code": "USA", "country_name": "United States", "gold_tonnes": 8133.5},
            {"country_code": "CHN", "country_name": "China", "gold_tonnes": 2264.3},
            {"country_code": "DEU", "country_name": "Germany", "gold_tonnes": 3352.0},
        ]
        history_rows: list[dict] = []

        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = True
            mock_db.fetch_all = AsyncMock(side_effect=[latest_rows, history_rows])
            result = await store.get_top_countries_history(top_n=2, months=13)

        assert set(result.keys()) == {"USA", "DEU"}

    async def test_db_disabled_returns_empty(self):
        store = GoldReserveStore()
        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = False
            result = await store.get_top_countries_history(top_n=None, months=13)
        assert result == {}
```

- [ ] **Step 2: Run mypy to verify type fail**

Run: `mypy fcli/core/stores/gold.py`
Expected: FAIL — `top_n: int` 不接受 `None`

（pytest 此时也会 fail，因为 `top_n=None` 在 `[:None]` 切片下虽能运行但 mypy 报错；先看 mypy）

- [ ] **Step 3: Write minimal implementation**

修改 `fcli/core/stores/gold.py:218`，把方法签名 + 切片逻辑改为：

```python
async def get_top_countries_history(
    self, top_n: int | None = 5, months: int = 36
) -> dict[str, list[dict]]:
    """获取 Top N（或全部）国家的月度储备时序。

    Args:
        top_n: 取储备量前 N 国家；None 表示全部国家。
        months: 起始月份（向前回溯 N 月）。

    Returns:
        dict[country_code → list[{date, amount, country_name}]]，按日期升序。
    """
    if not Database.is_enabled():
        return {}

    latest = await Database.fetch_all(
        """
        SELECT DISTINCT ON (country_code)
            country_code, country_name, gold_tonnes
        FROM gold_reserves
        ORDER BY country_code, report_date DESC
        """
    )

    sorted_countries = sorted(latest, key=lambda x: x["gold_tonnes"] or 0, reverse=True)
    top_countries = sorted_countries if top_n is None else sorted_countries[:top_n]
    if not top_countries:
        return {}
```

（保留文件后续 `country_codes`/`code_to_name`/`placeholders`/SQL 查询段不变）

- [ ] **Step 4: Run test + mypy + ruff to verify**

Run: `pytest tests/unit/test_gold_store_topn_none.py -v && mypy fcli/core/stores/gold.py && ruff check fcli/core/stores/gold.py`
Expected: PASS（3 个 case 全过 + mypy + ruff 无错）

- [ ] **Step 5: Commit**

```bash
git add fcli/core/stores/gold.py tests/unit/test_gold_store_topn_none.py
git commit -m "refactor(gold): get_top_countries_history 支持 top_n=None 取全部国家"
```

---

## Task 3: Service 层 get_changes_summary

**Files:**
- Modify: `fcli/services/gold_reserve_service.py` (新增方法)
- Test: `tests/unit/test_gold_changes_summary.py` (新建)

**Interfaces:**
- Consumes:
  - `self._gold_reserve_store.get_top_countries_history(top_n=None, months=13) -> dict[str, list[dict]]`
  - `ChangeValue`, `CountryChange` from Task 1
- Produces:
  - `GoldReserveService.get_changes_summary(horizons: tuple[int, ...] = (1, 3, 6, 12)) -> list[CountryChange]`

- [ ] **Step 1: Write the failing test**

创建 `tests/unit/test_gold_changes_summary.py`：

```python
"""Unit tests for GoldReserveService.get_changes_summary."""

from unittest.mock import AsyncMock

import pytest

from fcli.core.models.gold import ChangeValue, CountryChange
from fcli.services.gold_reserve_service import GoldReserveService


def _make_service(store_mock):
    """构造 service 并注入 mock store。"""
    return GoldReserveService(
        gold_reserve_store=store_mock,
        imf_scraper=None,  # type: ignore[arg-type]
        gold_supply_demand_store=None,  # type: ignore[arg-type]
        cache=None,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
class TestGetChangesSummary:
    async def test_empty_store_returns_empty_list(self):
        store = AsyncMock()
        store.get_top_countries_history.return_value = {}
        svc = _make_service(store)
        result = await svc.get_changes_summary()
        assert result == []

    async def test_full_data_computes_all_horizons(self):
        store = AsyncMock()
        points_china = [
            {"date": "2024-01", "amount": 88.0, "country_name": "China"},
            {"date": "2024-07", "amount": 94.0, "country_name": "China"},
            {"date": "2024-10", "amount": 97.0, "country_name": "China"},
            {"date": "2024-12", "amount": 99.0, "country_name": "China"},
            {"date": "2025-01", "amount": 100.0, "country_name": "China"},
        ]
        points_usa = [
            {"date": "2024-01", "amount": 200.0, "country_name": "United States"},
            {"date": "2024-07", "amount": 195.0, "country_name": "United States"},
            {"date": "2024-10", "amount": 190.0, "country_name": "United States"},
            {"date": "2024-12", "amount": 180.0, "country_name": "United States"},
            {"date": "2025-01", "amount": 170.0, "country_name": "United States"},
        ]
        store.get_top_countries_history.return_value = {
            "CHN": points_china,
            "USA": points_usa,
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()

        assert len(result) == 2
        assert result[0].country_code == "CHN"  # 12m=+12 在前
        assert result[1].country_code == "USA"  # 12m=-30 在后
        chn = result[0]
        assert chn.change_1m is not None and chn.change_1m.absolute == pytest.approx(1.0)
        assert chn.change_3m is not None and chn.change_3m.absolute == pytest.approx(3.0)
        assert chn.change_6m is not None and chn.change_6m.absolute == pytest.approx(6.0)
        assert chn.change_12m is not None and chn.change_12m.absolute == pytest.approx(12.0)
        assert chn.change_12m.percent == pytest.approx(12.0 / 88.0)

    async def test_short_history_marks_missing_horizons_none(self):
        store = AsyncMock()
        short_points = [
            {"date": "2024-09", "amount": 50.0, "country_name": "NewCountry"},
            {"date": "2024-10", "amount": 50.5, "country_name": "NewCountry"},
            {"date": "2024-11", "amount": 51.0, "country_name": "NewCountry"},
            {"date": "2024-12", "amount": 51.5, "country_name": "NewCountry"},
            {"date": "2025-01", "amount": 52.0, "country_name": "NewCountry"},
        ]
        store.get_top_countries_history.return_value = {"NEW": short_points}
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert len(result) == 1
        cc = result[0]
        assert cc.change_1m is not None
        assert cc.change_3m is not None
        assert cc.change_6m is None
        assert cc.change_12m is None

    async def test_zero_prev_amount_marks_none(self):
        store = AsyncMock()
        points = [
            {"date": "2024-12", "amount": 0.0, "country_name": "Zero"},
            {"date": "2025-01", "amount": 10.0, "country_name": "Zero"},
        ]
        store.get_top_countries_history.return_value = {"ZERO": points}
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].change_1m is None

    async def test_sort_tiebreak_by_country_code(self):
        store = AsyncMock()
        base_points = [
            {"date": "2024-01", "amount": 100.0, "country_name": "X"},
            {"date": "2025-01", "amount": 110.0, "country_name": "X"},
        ]
        store.get_top_countries_history.return_value = {
            "ZZZ": [dict(p, country_name="Zzz") for p in base_points],
            "AAA": [dict(p, country_name="Aaa") for p in base_points],
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].country_code == "AAA"
        assert result[1].country_code == "ZZZ"

    async def test_missing_12m_sorts_last(self):
        store = AsyncMock()
        store.get_top_countries_history.return_value = {
            "FULL": [
                {"date": "2024-01", "amount": 100.0, "country_name": "Full"},
                {"date": "2025-01", "amount": 110.0, "country_name": "Full"},
            ],
            "SHORT": [
                {"date": "2025-01", "amount": 9999.0, "country_name": "Short"},
            ],
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].country_code == "FULL"
        assert result[1].country_code == "SHORT"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_gold_changes_summary.py -v`
Expected: FAIL with `AttributeError: 'GoldReserveService' object has no attribute 'get_changes_summary'`

- [ ] **Step 3: Write minimal implementation**

先在 `fcli/services/gold_reserve_service.py` 顶部 import 区追加（如未导入）：

```python
from ..core.models.gold import ChangeValue, CountryChange
```

然后在 `GoldReserveService` 类中（建议放在 `get_top_trend_data` 方法之后）追加：

```python
async def get_changes_summary(
    self,
    horizons: tuple[int, ...] = (1, 3, 6, 12),
) -> list[CountryChange]:
    """取所有国家在指定区间的储备变动，按 12m 绝对变动降序排列。

    Args:
        horizons: 区间月份元组，默认 (1, 3, 6, 12)。

    Returns:
        list[CountryChange]，按 12m 绝对变动降序；缺失视为 -∞ 排末尾；
        同值按 country_code 字典序升序兜底。
    """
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
        changes.append(
            CountryChange(
                country_code=code,
                country_name=current.get("country_name", code),
                current_amount=current["amount"],
                current_date=current["date"],
                **change_fields,
            )
        )

    # 排序：12m 绝对变动降序；缺失视为 -∞；同值按 country_code 字典序升序兜底
    # 利用 Python sort 稳定性：先按次键升序，再按主键降序
    changes.sort(key=lambda c: c.country_code)
    changes.sort(
        key=lambda c: c.change_12m.absolute if c.change_12m else float("-inf"),
        reverse=True,
    )
    return changes
```

- [ ] **Step 4: Run test + mypy + ruff to verify**

Run: `pytest tests/unit/test_gold_changes_summary.py -v && mypy fcli/services/gold_reserve_service.py && ruff check fcli/services/gold_reserve_service.py`
Expected: PASS（6 个 case 全过）

- [ ] **Step 5: Commit**

```bash
git add fcli/services/gold_reserve_service.py tests/unit/test_gold_changes_summary.py
git commit -m "feat(gold): 新增 get_changes_summary 计算多国 1/3/6/12 月变动"
```

---

## Task 4: Presenter 渲染变动表

**Files:**
- Modify: `fcli/utils/gold_presenter.py` (新增方法 + 删除 `print_gold_history`)
- Test: `tests/unit/test_gold_changes_presenter.py` (新建)

**Interfaces:**
- Consumes:
  - `CountryChange`, `ChangeValue` from Task 1
  - `console` from `fcli/utils/base_presenter.py`
- Produces:
  - `GoldPresenter.print_gold_changes_table(changes: list[CountryChange]) -> None`
  - `GoldPresenter._format_change_cell(change: ChangeValue | None) -> str`
  - **删除**：`GoldPresenter.print_gold_history`（无人调用，死代码清理）

- [ ] **Step 1: Write the failing test**

创建 `tests/unit/test_gold_changes_presenter.py`：

```python
"""Unit tests for GoldPresenter change table rendering."""

from io import StringIO
from unittest.mock import patch

from rich.console import Console

from fcli.core.models.gold import ChangeValue, CountryChange
from fcli.utils import gold_presenter
from fcli.utils.gold_presenter import GoldPresenter


def _capture_render(func) -> str:
    """运行 presenter 方法并捕获 console 输出。"""
    original_console = gold_presenter.console
    buffer = StringIO()
    test_console = Console(file=buffer, force_terminal=False, width=200)
    gold_presenter.console = test_console
    try:
        func()
    finally:
        gold_presenter.console = original_console
    return buffer.getvalue()


class TestFormatChangeCell:
    def test_none_returns_dim_dash(self):
        result = GoldPresenter._format_change_cell(None)
        assert "-" in result
        assert "dim" in result

    def test_positive_change_red_bold(self):
        cv = ChangeValue(absolute=12.3, percent=0.005)
        result = GoldPresenter._format_change_cell(cv)
        assert "+12.3" in result
        assert "+0.50%" in result
        assert "red" in result
        assert "bold" in result

    def test_negative_change_green_bold(self):
        cv = ChangeValue(absolute=-5.0, percent=-0.002)
        result = GoldPresenter._format_change_cell(cv)
        assert "-5.0" in result
        assert "-0.20%" in result
        assert "green" in result

    def test_zero_change_white(self):
        cv = ChangeValue(absolute=0.0, percent=0.0)
        result = GoldPresenter._format_change_cell(cv)
        assert "+0.0" in result or "0.0" in result
        assert "white" in result
        assert "red" not in result
        assert "green" not in result


class TestPrintGoldChangesTable:
    def test_empty_prints_warning(self):
        with patch.object(GoldPresenter, "print_warning") as mock_warn:
            GoldPresenter.print_gold_changes_table([])
            mock_warn.assert_called_once()
            assert "暂无变动数据" in mock_warn.call_args[0][0]

    def test_renders_all_columns_and_rows(self):
        changes = [
            CountryChange(
                country_code="CHN",
                country_name="China",
                current_amount=2264.3,
                current_date="2025-06",
                change_1m=ChangeValue(absolute=1.0, percent=0.0004),
                change_3m=ChangeValue(absolute=3.0, percent=0.0013),
                change_6m=ChangeValue(absolute=6.0, percent=0.0027),
                change_12m=ChangeValue(absolute=12.0, percent=0.0053),
            ),
            CountryChange(
                country_code="USA",
                country_name="United States",
                current_amount=8133.5,
                current_date="2025-06",
                change_1m=None,
                change_3m=None,
                change_6m=ChangeValue(absolute=-2.3, percent=-0.0003),
                change_12m=ChangeValue(absolute=-5.0, percent=-0.0006),
            ),
        ]

        output = _capture_render(lambda: GoldPresenter.print_gold_changes_table(changes))

        assert "全球央行黄金储备变动汇总" in output
        assert "China" in output
        assert "United States" in output
        assert "1月变动" in output
        assert "3月变动" in output
        assert "6月变动" in output
        assert "12月变动" in output
        assert "+12.0" in output
        assert "-" in output
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_gold_changes_presenter.py -v`
Expected: FAIL with `AttributeError: type object 'GoldPresenter' has no attribute 'print_gold_changes_table'`

- [ ] **Step 3: Write minimal implementation**

修改 `fcli/utils/gold_presenter.py`：

**3a. 顶部 import 区追加**（如未导入）：

```python
from ..core.models.gold import ChangeValue, CountryChange
```

**3b. 删除 `print_gold_history` 方法（line 191-221），替换为**：

```python
    @staticmethod
    def print_gold_changes_table(changes: list[CountryChange]) -> None:
        """渲染所有国家 1/3/6/12 月储备变动汇总表。

        Args:
            changes: 已排序的变动列表（按 12m 绝对变动降序）。
        """
        if not changes:
            GoldPresenter.print_warning("暂无变动数据，请先 fcli gold -u 更新")
            return

        table = Table(
            box=box.SIMPLE,
            header_style="bold yellow",
            title="全球央行黄金储备变动汇总（按 12月绝对变动降序）",
        )
        table.add_column("排名", justify="center", style="dim", width=4)
        table.add_column("国家/组织", justify="left", width=18)
        table.add_column("当前储备(吨)", justify="right", style="bold", width=12)
        table.add_column("数据日期", justify="center", style="dim", width=10)
        table.add_column("1月变动", justify="right", width=18)
        table.add_column("3月变动", justify="right", width=18)
        table.add_column("6月变动", justify="right", width=18)
        table.add_column("12月变动", justify="right", style="bold cyan", width=18)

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
        """格式化变动单元格为 '+12.3 (+0.50%)' 格式。

        Args:
            change: 变动值；None 表示数据不足。

        Returns:
            带 rich 标记的字符串：增持红色 / 减持绿色 / 零白色 / 缺失灰色。
        """
        if change is None:
            return "[dim]-[/dim]"
        if change.absolute > 0:
            style = "bold red"
        elif change.absolute < 0:
            style = "bold green"
        else:
            style = "white"
        sign = "+" if change.absolute >= 0 else ""
        return (
            f"[{style}]{sign}{change.absolute:.1f} "
            f"({sign}{change.percent * 100:.2f}%)[/{style}]"
        )
```

- [ ] **Step 4: Run test + mypy + ruff + verify no broken refs**

Run: `pytest tests/unit/test_gold_changes_presenter.py -v && mypy fcli/utils/gold_presenter.py && ruff check fcli/utils/gold_presenter.py`
Expected: PASS（6 个 case 全过）

确认 `print_gold_history` 已无引用：

```bash
grep -rn "print_gold_history" fcli/ tests/
```
Expected: 无输出

- [ ] **Step 5: Commit**

```bash
git add fcli/utils/gold_presenter.py tests/unit/test_gold_changes_presenter.py
git commit -m "feat(gold): 新增变动汇总表渲染 + 移除死代码 print_gold_history"
```

---

## Task 5: CLI history 命令改造

**Files:**
- Modify: `fcli/commands/gold.py:51-75` (`history` 命令 + `_history` 函数)
- Modify: `tests/unit/test_gold_cmd.py` (import + 新增 TestHistory 类)

**Interfaces:**
- Consumes:
  - `container.gold_reserve_service.get_changes_summary() -> list[CountryChange]` (Task 3)
  - `ConsolePresenter.print_gold_changes_table(changes)` (Task 4)
- Produces: 改造后的 CLI 命令 `fcli gold history`（无参数）

- [ ] **Step 1: Write the failing test**

修改 `tests/unit/test_gold_cmd.py`：

**1a. 顶部 import 修改**：把 `from fcli.commands.gold import _reserves, _supply` 改为：

```python
from fcli.commands.gold import _history, _reserves, _supply
```

**1b. 文件末尾追加**：

```python
from fcli.core.models.gold import ChangeValue, CountryChange


def _sample_changes():
    return [
        CountryChange(
            country_code="CHN",
            country_name="China",
            current_amount=2264.3,
            current_date="2025-06",
            change_1m=ChangeValue(absolute=1.0, percent=0.0004),
            change_3m=ChangeValue(absolute=3.0, percent=0.0013),
            change_6m=ChangeValue(absolute=6.0, percent=0.0027),
            change_12m=ChangeValue(absolute=12.0, percent=0.0053),
        ),
    ]


class TestHistory:
    async def test_history_with_data(self, mock_container, mock_presenter):
        mock_container.gold_reserve_service.get_changes_summary.return_value = _sample_changes()

        await _history()

        mock_container.gold_reserve_service.get_changes_summary.assert_called_once()
        mock_presenter.print_gold_changes_table.assert_called_once()
        rendered = mock_presenter.print_gold_changes_table.call_args[0][0]
        assert len(rendered) == 1
        assert rendered[0].country_code == "CHN"

    async def test_history_empty_warns(self, mock_container, mock_presenter):
        mock_container.gold_reserve_service.get_changes_summary.return_value = []

        await _history()

        mock_presenter.print_warning.assert_called_once()
        assert "暂无变动数据" in mock_presenter.print_warning.call_args[0][0]
        mock_presenter.print_gold_changes_table.assert_not_called()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_gold_cmd.py::TestHistory -v`
Expected: FAIL with `ImportError: cannot import name '_history' from 'fcli.commands.gold'`

- [ ] **Step 3: Write minimal implementation**

修改 `fcli/commands/gold.py`：

**3a. 替换 `history` 命令（line 51-63）**：

```python
@app.command()
def history():
    """黄金储备变动汇总（所有国家 1/3/6/12 月变动，按 12 月绝对变动降序）。

    替代旧版单国时序表。如需 Top 20 静态视图，请用 `fcli gold` 默认命令。

    示例:
        fcli gold history              # 查看全部国家变动汇总
    """
    run_command(_history(), "获取变动汇总失败")
```

**3b. 替换 `_history` 函数（line 66-75）**：

```python
async def _history() -> None:
    async with container.session():
        with ConsolePresenter.status("获取储备变动汇总..."):
            changes = await container.gold_reserve_service.get_changes_summary()
        if not changes:
            ConsolePresenter.print_warning("暂无变动数据，请先 fcli gold -u 更新")
            return
        ConsolePresenter.print_gold_changes_table(changes)
```

- [ ] **Step 4: Run all gold tests + mypy + ruff**

Run: `pytest tests/unit/test_gold_cmd.py tests/unit/test_gold_models.py tests/unit/test_gold_changes_summary.py tests/unit/test_gold_changes_presenter.py tests/unit/test_gold_store_topn_none.py -v && mypy fcli && ruff check fcli`
Expected: PASS（所有 case 全过）

- [ ] **Step 5: Commit**

```bash
git add fcli/commands/gold.py tests/unit/test_gold_cmd.py
git commit -m "feat(gold): 改造 history 命令为多国变动汇总表（去单国参数）"
```

---

## Task 6: 全量回归 + 手动 smoke 准备

**Files:** 无代码改动，仅运行验证

- [ ] **Step 1: 全量 pytest**

Run: `pytest -q`
Expected: 全过（含新增约 22 case：7 model + 3 store + 6 service + 6 presenter + 2 cli = 24）

- [ ] **Step 2: ruff + mypy 全量**

Run: `ruff check fcli && mypy fcli`
Expected: PASS

- [ ] **Step 3: 手动 smoke 测试指引**

```bash
# 应用 migration（如未应用）
docker exec fcli-postgres psql -U postgres -d fcli -f data/migrations/20260501_*.sql

# 强制更新数据
fcli gold -u

# 测试新命令
fcli gold history               # 应显示 90+ 国家 × 1/3/6/12 月变动表
fcli gold history -h            # 应显示无参数 help
fcli gold                       # 默认命令应仍正常（Top 20）
fcli gold supply                # 供需应仍正常
```

- [ ] **Step 4: 最终 commit（如有 docs 更新）**

如有 README / CLAUDE.md 命令行为变更需更新，在此 commit；否则跳过。

---

## Self-Review Checklist

**Spec coverage**：
- ✅ Section 2 目标 1（去 `<country>` 参数）→ Task 5
- ✅ Section 2 目标 2（4 列变动表）→ Task 4
- ✅ Section 2 目标 3（合并显示绝对值+百分比）→ Task 4 `_format_change_cell`
- ✅ Section 2 目标 4（按 12m 绝对变动降序）→ Task 3 排序逻辑 + test_sort_tiebreak_by_country_code
- ✅ Section 2 目标 5（全部国家）→ Task 2 top_n=None + Task 3 遍历
- ✅ Section 5 性能验收 → Task 6 Step 1
- ✅ Section 5 数据一致性（缺失视为 -∞）→ Task 3 排序 + test_missing_12m_sorts_last
- ✅ Section 8 错误处理（DB 未启用 / 时序不足 / 除零 / 全空）→ Task 3 + Task 5
- ✅ Section 9 测试计划 8 case → 实际覆盖 24 case（超覆盖）

**Placeholder scan**：无 TBD / TODO / "implement later" / "add appropriate X"

**Type consistency**：
- `ChangeValue.absolute: float` / `percent: float` — 一致
- `CountryChange.change_Xm: ChangeValue | None` — 一致
- `get_changes_summary(horizons: tuple[int, ...]) -> list[CountryChange]` — 一致
- `print_gold_changes_table(changes: list[CountryChange]) -> None` — 一致
- `_format_change_cell(change: ChangeValue | None) -> str` — 一致
