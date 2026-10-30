# 行情源注册表架构实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用「能力声明 + 注册表 + 通用路由」重构行情获取层：新增源只需 1 个类 + 1 行注册，并接入易天富盘中估算估值源（场外基金从日净值升级为盘中估算+日净值兜底）。

**Architecture:** `QuoteSourceABC` 增加 `supports(asset)`/`validate(quote)`/`data_kinds`；`SourceRegistry` 按单一配置优先序过滤 supports 得到每个资产的候选源链；`QuoteService` 瘦身为纯编排器（缓存→候选链→逐源 fetch→validate→按 data_kind 写缓存→失败留痕）；GLOBAL 批量代码迁回东财源内部；新增 `Etf88EstimateSource`。

**Tech Stack:** Python 3.10+/asyncio、pydantic v2、pytest（asyncio_mode=auto, session loop）、ruff（line-length 120）。

**Spec:** `docs/superpowers/specs/2026-10-30-quote-source-registry-design.md`

## Global Constraints

- 每个任务完成时 `ruff check --fix && ruff format` 必须通过（项目 AGENTS.md 硬性要求）
- 基线：当前 229 个测试全绿；任何任务不得使既有测试转红
- `ETFPremiumService` 对 `FundNavQuoteSource.fetch_base_nav/fetch_nav_nav_history` 的直接依赖**零改动**（spec §6）
- `Quote.extra["data_type"]` 历史缓存条目必须兼容读取（spec §6）
- 使用端（commands/watchlist_service）零改动（spec §2 目标 1）
- 命令层对源零感知：任何 `container.xxx_source` 形式的注入不得出现在 commands 层

## Review Focus

1. **场外基金误进股票源**（163806 语义：eastmoney 返回 price=0）→ validate 必须拒绝并落链 → Task 2/6 测试
2. **etf88 非交易时段/字段缺失**（sjzf/pld 为 "---"、gzdate 陈旧、data 空数组）→ 解析必须防御性返回 None 而非抛错/返回 0 价 → Task 7 测试
3. **缓存中的旧 `extra["data_type"]="daily_nav"` 条目** → 读回时必须映射为 data_kind 且 TTL 逻辑不回退 → Task 6 测试
4. **GLOBAL 资产与普通资产混排批量请求** → eastmoney fetch_all 必须正确分组分派（GLOBAL 走 batch 端点，其余走单只）→ Task 5 测试
5. **源异常 vs 源返回无效值**（网络异常 / 200+软404 形状不符）→ 两种失败都继续链，但 schema 失败计数告警必须区分 → Task 6 测试

---

### Task 1: `DataKind` 枚举 + `Quote.data_kind` 字段

**Files:**
- Modify: `fcli/core/models/base.py`（AssetType/Market 所在文件，追加枚举）
- Modify: `fcli/core/models/asset.py:23-37`（Quote 追加字段）
- Modify: `fcli/core/models/__init__.py`（导出 DataKind）
- Test: `tests/unit/test_data_kind.py`

**Interfaces:**
- Produces: `DataKind(str, Enum)`，成员 `REALTIME="realtime"` / `ESTIMATE="estimate"` / `DAILY_NAV="daily_nav"`；`Quote.data_kind: DataKind = DataKind.REALTIME`。后续所有任务引用这两个名字。

- [ ] **Step 1: 写失败测试**

```python
"""DataKind 与 Quote.data_kind 字段测试。"""

from datetime import datetime

from fcli.core.models import AssetType, DataKind, Market, Quote


def _quote(**kw) -> Quote:
    base = dict(
        code="510300", name="沪深300ETF", price=4.0, change_percent=1.0,
        update_time=datetime(2026, 10, 30, 14, 0), market=Market.CN, type=AssetType.FUND,
    )
    base.update(kw)
    return Quote(**base)


def test_quote_default_data_kind_is_realtime():
    assert _quote().data_kind is DataKind.REALTIME


def test_quote_accepts_explicit_data_kind():
    q = _quote(data_kind=DataKind.ESTIMATE)
    assert q.data_kind is DataKind.ESTIMATE
    assert q.data_kind.value == "estimate"


def test_data_kind_values_are_strings():
    assert {k.value for k in DataKind} == {"realtime", "estimate", "daily_nav"}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_data_kind.py -v`
Expected: FAIL — `ImportError: cannot import name 'DataKind'`

- [ ] **Step 3: 最小实现**

`fcli/core/models/base.py` 在 Market 枚举之后追加（与 AssetType/Market 同款风格）：

```python
class DataKind(str, Enum):
    """行情数据种类（估值≠净值，spec §3.1）。"""

    REALTIME = "realtime"    # 场内实时行情
    ESTIMATE = "estimate"    # 盘中估算估值（带溯源元数据）
    DAILY_NAV = "daily_nav"  # 日净值（非实时）
```

`fcli/core/models/asset.py` 的 Quote：`from .base import AssetType, DataKind, Market`，在 `type: AssetType` 之后加：

```python
    data_kind: DataKind = DataKind.REALTIME
```

`fcli/core/models/__init__.py`：`from .base import AssetType, DataKind, Market`，`__all__` 增加 `"DataKind"`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/unit/test_data_kind.py -v`
Expected: 3 passed

- [ ] **Step 5: ruff + 全量回归 + 提交**

```bash
ruff check --fix && ruff format && python -m pytest -q
git add fcli/core/models/base.py fcli/core/models/asset.py fcli/core/models/__init__.py tests/unit/test_data_kind.py
git commit -m "feat(quote): add DataKind enum and Quote.data_kind field"
```

---

### Task 2: `QuoteSourceABC` 增加 supports / validate / data_kinds

**Files:**
- Modify: `fcli/core/interfaces/source.py:22-31`
- Test: `tests/unit/test_quote_source_abc.py`

**Interfaces:**
- Produces: `QuoteSourceABC.data_kinds: ClassVar[set[DataKind]]`（默认 `{DataKind.REALTIME}`）；`async def supports(self, asset: Asset) -> bool`（默认 `True`）；`def validate(self, quote: Quote) -> bool`（默认 `quote.price > 0 and quote.code and quote.name`）。Task 3/5/6/7 依赖这三个成员名。

- [ ] **Step 1: 写失败测试**

```python
"""QuoteSourceABC 能力声明接口测试。"""

from datetime import datetime

from fcli.core.interfaces.source import QuoteSourceABC
from fcli.core.models import Asset, AssetType, DataKind, Market, Quote


class _StubSource(QuoteSourceABC):
    @property
    def name(self) -> str:
        return "stub"

    async def fetch_single(self, asset):
        return None

    async def fetch_all(self, assets):
        return []


def _asset(code="510300", type_=AssetType.FUND) -> Asset:
    return Asset(code=code, api_code=f"of{code}", name="x", market=Market.CN, type=type_)


def _quote(price=4.0, **kw) -> Quote:
    base = dict(
        code="510300", name="沪深300ETF", price=price, change_percent=1.0,
        update_time=datetime(2026, 10, 30, 14, 0), market=Market.CN, type=AssetType.FUND,
    )
    base.update(kw)
    return Quote(**base)


def test_default_data_kinds_is_realtime():
    assert _StubSource().data_kinds == {DataKind.REALTIME}


async def test_default_supports_all_assets():
    assert await _StubSource().supports(_asset()) is True


def test_validate_rejects_zero_price():
    """163806 语义：eastmoney 对场外基金返回 price=0 必须被拒。"""
    assert _StubSource().validate(_quote(price=0.0)) is False
    assert _StubSource().validate(_quote(price=-1.0)) is False


def test_validate_accepts_normal_quote():
    assert _StubSource().validate(_quote()) is True


def test_validate_rejects_missing_identity():
    assert _StubSource().validate(_quote(name="")) is False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_quote_source_abc.py -v`
Expected: FAIL — `AttributeError: data_kinds`（或 supports/validate 不存在）

- [ ] **Step 3: 最小实现**

`fcli/core/interfaces/source.py` 重写 QuoteSourceABC（DataSourceABC/ForexSourceABC 不动）：

```python
from typing import TYPE_CHECKING, Any, ClassVar

from ..models.base import DataKind

if TYPE_CHECKING:
    from ..models import Asset, ExchangeRate, Quote


class QuoteSourceABC(DataSourceABC):
    """Abstract base class for quote sources（能力声明版，spec §3.2）."""

    data_kinds: ClassVar[set[DataKind]] = {DataKind.REALTIME}

    async def supports(self, asset: "Asset") -> bool:
        """该源是否受理此资产；默认全部受理，子类按自身规则覆写。"""
        return True

    def validate(self, quote: "Quote") -> bool:
        """内容 schema 验证（fundgz 之死教训：200+软404 只能靠内容识别）。

        默认规则：price>0 且 code/name 非空。子类可加强。
        """
        return bool(quote.price and quote.price > 0 and quote.code and quote.name)

    @abstractmethod
    async def fetch_single(self, asset: "Asset") -> "Quote | None":
        pass

    @abstractmethod
    async def fetch_all(self, assets: "list[Asset]") -> "list[Quote]":
        pass
```

注意：`Any` 若未用到不要 import（ruff F401）。`DataKind` 从 `..models.base` 导入（运行时导入，非 TYPE_CHECKING，因为 ClassVar 默认值在类创建时求值）。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `python -m pytest tests/unit/test_quote_source_abc.py -v && python -m pytest -q`
Expected: 5 passed；全量 232+ passed（新增 5 个）

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/core/interfaces/source.py tests/unit/test_quote_source_abc.py
git commit -m "feat(quote): add supports/validate/data_kinds to QuoteSourceABC"
```

---

### Task 3: 三个既有源的 supports 覆写

**Files:**
- Modify: `fcli/services/scrapers/eastmoney_quote_source.py`
- Modify: `fcli/services/scrapers/sina_quote_source.py`
- Modify: `fcli/services/scrapers/fund_nav_quote_source.py`
- Test: `tests/unit/test_source_supports.py`

**Interfaces:**
- Consumes: Task 2 的 `supports` 钩子；既有 `code_mapper.is_likely_listed(code)`。
- Produces: 覆写矩阵——eastmoney/sina：非 FUND → True，FUND → `is_likely_listed(code)`；fund_nav：FUND → True 否则 False；fund_nav 的 `data_kinds = {DataKind.DAILY_NAV}`。GLOBAL 市场资产：eastmoney → True（Task 5 实现其批量路径）。

- [ ] **Step 1: 写失败测试**

```python
"""各源 supports 能力矩阵测试。"""

from fcli.core.models import Asset, AssetType, DataKind, Market
from fcli.services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource
from fcli.services.scrapers.sina_quote_source import SinaQuoteSource


def _asset(code, market=Market.CN, type_=AssetType.STOCK) -> Asset:
    return Asset(code=code, api_code=code, name="x", market=market, type=type_)


async def test_stock_sources_accept_stocks_and_indices():
    for src in (EastmoneyQuoteSource.__new__(EastmoneyQuoteSource), SinaQuoteSource.__new__(SinaQuoteSource)):
        assert await src.supports(_asset("600519")) is True
        assert await src.supports(_asset("000300", type_=AssetType.INDEX)) is True
        assert await src.supports(_asset("AAPL", market=Market.US)) is True
        assert await src.supports(_asset("XAU", market=Market.GLOBAL, type_=AssetType.INDEX)) is True


async def test_stock_sources_reject_otc_fund_but_accept_listed():
    for src in (EastmoneyQuoteSource.__new__(EastmoneyQuoteSource), SinaQuoteSource.__new__(SinaQuoteSource)):
        assert await src.supports(_asset("510300", type_=AssetType.FUND)) is True  # 场内
        assert await src.supports(_asset("007605", type_=AssetType.FUND)) is False  # 场外（0 开头）


async def test_fund_nav_only_supports_fund():
    src = FundNavQuoteSource.__new__(FundNavQuoteSource)
    assert await src.supports(_asset("007605", type_=AssetType.FUND)) is True
    assert await src.supports(_asset("600519")) is False


def test_fund_nav_declares_daily_nav_kind():
    assert FundNavQuoteSource.data_kinds == {DataKind.DAILY_NAV}
```

注意：用 `__new__` 绕过构造器（supports 不依赖实例状态）；若实现中 supports 需要 self 属性则改为正常构造 + mock。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_source_supports.py -v`
Expected: FAIL — 默认 supports 全 True，`007605` 用例断言失败；data_kinds 断言失败

- [ ] **Step 3: 实现（三个文件各加覆写）**

eastmoney 与 sina（两文件同款，import 处加 `from ...core.models.base import AssetType` 与 `from ...core.code_mapper import code_mapper`——sina 已 TYPE_CHECKING 导入 Asset 的，supports 需要运行时类型判断，改为顶部 `from ...core.models import Asset`；eastmoney 已有）：

```python
    async def supports(self, asset: Asset) -> bool:
        """场内资产（含 ETF/LOF）走股票行情；场外基金不支持（spec §3.2）。"""
        if asset.type != AssetType.FUND:
            return True
        return code_mapper.is_likely_listed(asset.code)
```

fund_nav（`DATA_TYPE = "daily_nav"` 类属性旁）：

```python
    data_kinds = {DataKind.DAILY_NAV}

    async def supports(self, asset: Asset) -> bool:
        return asset.type == AssetType.FUND
```

（fund_nav 文件 import 处补 `DataKind`；它已 import Asset。）

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `python -m pytest tests/unit/test_source_supports.py -v && python -m pytest -q`
Expected: 4 passed；全量绿

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/services/scrapers/eastmoney_quote_source.py fcli/services/scrapers/sina_quote_source.py fcli/services/scrapers/fund_nav_quote_source.py tests/unit/test_source_supports.py
git commit -m "feat(quote): supports() overrides for existing sources"
```

---

### Task 4: `SourceRegistry`

**Files:**
- Create: `fcli/services/quote_registry.py`
- Test: `tests/unit/test_quote_registry.py`

**Interfaces:**
- Consumes: Task 2/3 的 `QuoteSourceABC.supports`。
- Produces: `SourceRegistry(sources: list[QuoteSourceABC], priority: list[str])`；`async def candidates(self, asset: Asset) -> list[QuoteSourceABC]`。Task 6/8 按此签名使用。未列入 priority 的源排到链尾（按注册序），不丢弃。

- [ ] **Step 1: 写失败测试**

```python
"""SourceRegistry 候选链测试。"""

from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market
from fcli.services.quote_registry import SourceRegistry


def _src(name: str, supported: bool) -> MagicMock:
    s = MagicMock()
    s.name = name
    s.supports = AsyncMock(return_value=supported)
    return s


def _asset(type_=AssetType.STOCK, code="600519") -> Asset:
    return Asset(code=code, api_code=code, name="x", market=Market.CN, type=type_)


async def test_candidates_filtered_by_supports_and_ordered_by_priority():
    em, sina, fund_nav = _src("eastmoney", True), _src("sina", True), _src("fund_nav", False)
    reg = SourceRegistry(sources=[sina, fund_nav, em], priority=["eastmoney", "sina", "fund_nav"])
    assert await reg.candidates(_asset()) == [em, sina]


async def test_otc_fund_gets_estimate_and_nav_chain():
    """场外基金：股票源 supports=False → 只剩估值/净值源（spec §3.3）。"""
    em, sina, etf88, fund_nav = _src("eastmoney", False), _src("sina", False), _src("etf88", True), _src("fund_nav", True)
    reg = SourceRegistry([em, sina, etf88, fund_nav], ["eastmoney", "sina", "etf88", "fund_nav"])
    assert await reg.candidates(_asset(type_=AssetType.FUND, code="007605")) == [etf88, fund_nav]


async def test_unlisted_source_goes_to_tail_not_dropped():
    extra = _src("ghost", True)
    em = _src("eastmoney", True)
    reg = SourceRegistry([extra, em], ["eastmoney"])
    assert await reg.candidates(_asset()) == [em, extra]


async def test_empty_registry_returns_empty():
    reg = SourceRegistry([], [])
    assert await reg.candidates(_asset()) == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_quote_registry.py -v`
Expected: FAIL — `ModuleNotFoundError: fcli.services.quote_registry`

- [ ] **Step 3: 实现**

```python
"""SourceRegistry —— 按配置优先序 + supports 过滤生成候选源链（spec §3.3）."""

from __future__ import annotations

from ..core.interfaces.source import QuoteSourceABC
from ..core.models import Asset
from ..utils.logger import quote_logger as logger


class SourceRegistry:
    """行情源注册表。

    sources 注册序仅作兜底排序；candidates 的顺序以 priority（配置
    quote_priority）为准，未列入 priority 的源排在链尾（按注册序）。
    """

    def __init__(self, sources: list[QuoteSourceABC], priority: list[str]):
        self._sources = list(sources)
        self._priority = list(priority)

    def _ordered(self) -> list[QuoteSourceABC]:
        rank = {name: i for i, name in enumerate(self._priority)}
        return sorted(self._sources, key=lambda s: (rank.get(s.name, len(rank)),))

    async def candidates(self, asset: Asset) -> list[QuoteSourceABC]:
        """返回受理该资产的源链（有序）。supports 抛异常视为不受理并留痕。"""
        chain = []
        for source in self._ordered():
            try:
                if await source.supports(asset):
                    chain.append(source)
            except Exception as e:  # R12：不静默吞
                logger.warning(f"supports() failed for source={source.name} asset={asset.code}: {e}")
        return chain
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/unit/test_quote_registry.py -v`
Expected: 4 passed

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/services/quote_registry.py tests/unit/test_quote_registry.py
git commit -m "feat(quote): SourceRegistry with priority-ordered candidate chains"
```

---

### Task 5: GLOBAL 批量迁入 `EastmoneyQuoteSource`

**Files:**
- Modify: `fcli/services/scrapers/eastmoney_quote_source.py`
- Test: `tests/unit/test_eastmoney_global_batch.py`

**Interfaces:**
- Consumes: `QuoteService._fetch_global_batch`（`fcli/services/quote_service.py:263-316`）的现有逻辑——本任务把它搬进源内后，Task 6 将删除 service 侧原方法。
- Produces: `EastmoneyQuoteSource.fetch_all` 对 `Market.GLOBAL` 资产走批量端点 `em.batch_quote_url`（secid 组装 `code_mapper.to_eastmoney_secid(asset.api_code, asset.market)`，字段 `em.BATCH_FIELDS/F_BATCH_*`），非 GLOBAL 走原 gather。GLOBAL 单只 `fetch_single` 同样可用（secid 逻辑已通用）。

- [ ] **Step 1: 写失败测试**

```python
"""EastmoneyQuoteSource GLOBAL 批量分派测试。"""

import json
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import Asset, AssetType, Market
from fcli.services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource


def _make_source(batch_payload: dict) -> EastmoneyQuoteSource:
    src = EastmoneyQuoteSource.__new__(EastmoneyQuoteSource)
    src._http_client = MagicMock()
    src._http_client.fetch = AsyncMock(return_value=batch_payload)
    src._config = MagicMock()
    em = src._config.datasource.eastmoney
    em.batch_quote_url = "https://push2.eastmoney.com/api/qt/ulist.np/get"
    em.BATCH_FIELDS = "f1,f2,f3,f12,f14"
    em.F_BATCH_CODE, em.F_BATCH_NAME = "f12", "f14"
    em.F_BATCH_PRICE, em.F_BATCH_CHANGE = "f2", "f3"
    em.F_BATCH_HIGH, em.F_BATCH_LOW, em.F_BATCH_VOLUME = "f15", "f16", "f5"
    return src


def _global_asset(code="XAU", api_code="XAU") -> Asset:
    return Asset(code=code, api_code=api_code, name=code, market=Market.GLOBAL, type=AssetType.INDEX)


async def test_fetch_all_routes_global_assets_to_batch_endpoint():
    payload = {
        "rc": 0,
        "data": {"diff": [
            {"f12": "XAU", "f14": "伦敦金", "f2": 2650.0, "f3": 0.8, "f15": 2660.0, "f16": 2640.0, "f5": 1000},
        ]},
    }
    src = _make_source(payload)
    quotes = await src.fetch_all([_global_asset()])
    assert len(quotes) == 1
    q = quotes[0]
    assert q.code == "XAU" and q.price == 2650.0 and q.name == "伦敦金"
    # 走的是批量端点而非单只端点
    called_url = src._http_client.fetch.call_args[0][0]
    assert "ulist" in called_url or "batch" in called_url


async def test_fetch_all_mixed_global_and_cn():
    payload = {"rc": 0, "data": {"diff": [{"f12": "XAU", "f14": "伦敦金", "f2": 2650.0, "f3": 0.8}]}}
    src = _make_source(payload)
    # CN 股票在 batch payload 中无对应记录 → GLOBAL 返回 1 条，CN 走 fetch_single（http 同 mock，返回 batch payload 解析为 None）
    quotes = await src.fetch_all([_global_asset(), _global_asset("600519", "sh600519")])
    codes = [q.code for q in quotes]
    assert "XAU" in codes
```

注意：`_global_asset("600519", "sh600519")` 的 market 应为 `Market.CN`——实现时按市场分组断言；此处测试意图是混排不炸、GLOBAL 正确返回。实现若与该测试细节冲突，以「GLOBAL 走批量、非 GLOBAL 走原路径、混排不丢不重」为准调整断言。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_eastmoney_global_batch.py -v`
Expected: FAIL — GLOBAL 走 `to_eastmoney_secid` 单只路径，未调用批量端点

- [ ] **Step 3: 实现**

把 `quote_service.py` 的 `_fetch_global_batch`（L263-316）逻辑移入 `EastmoneyQuoteSource`（URL/字段常量引用 `self._config.datasource.eastmoney`，`self._http_client.fetch`），并改造 `fetch_all`：

```python
    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        from ...core.models.base import Market  # 顶部 import 更好

        global_assets = [a for a in assets if a.market == Market.GLOBAL]
        rest = [a for a in assets if a.market != Market.GLOBAL]
        tasks = []
        if global_assets:
            tasks.append(self._fetch_global_batch(global_assets))
        if rest:
            tasks.append(self._fetch_singles(rest))  # 原 gather 逻辑改名
        results = await asyncio.gather(*tasks, return_exceptions=True)
        quotes: list[Quote] = []
        for r in results:
            if isinstance(r, list):
                quotes.extend(r)
        return quotes
```

`_fetch_global_batch` 内 secid 组装、diff 解析、Quote 构造照搬 service 原实现（含 `asset.api_code.split(".")[1]` 的 code 提取），缓存写入调用留在 service（源不碰缓存）——即搬迁版不包含 `cache.async_set` 三行，返回 Quote 列表即可。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `python -m pytest tests/unit/test_eastmoney_global_batch.py -v && python -m pytest -q`
Expected: 2 passed；全量绿（service 的 `_fetch_global_batch` 仍在，行为不变）

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/services/scrapers/eastmoney_quote_source.py tests/unit/test_eastmoney_global_batch.py
git commit -m "feat(quote): move GLOBAL batch fetch into EastmoneyQuoteSource"
```

---

### Task 6: `QuoteService` 重写为编排器

**Files:**
- Modify: `fcli/services/quote_service.py`（大改：构造签名 + 删除 5 个方法 + 统一路径）
- Modify: `tests/unit/test_quote_service.py`（迁移既有用例到 registry 形态）
- Test: `tests/unit/test_quote_service.py`（同文件扩展）

**Interfaces:**
- Consumes: Task 4 `SourceRegistry.candidates`、Task 2 `validate`、Task 1 `DataKind`。
- Produces: `QuoteService(cache, config, http_client, cache_strategy, registry: SourceRegistry)`（`sources`/`fund_source` 参数删除）。Task 8 装配依赖此签名。公开方法 `fetch_single(asset)` / `fetch_all(assets)` 签名不变。

- [ ] **Step 1: 写失败测试（新用例 + 迁移既有）**

既有 `tests/unit/test_quote_service.py`（185 行）中所有构造 `QuoteService(sources=[...], fund_source=...)` 的用例改为构造 `SourceRegistry([...], [...priority])` 注入。新增落链用例：

```python
async def test_invalid_price_falls_through_chain(quote_svc_with_mock_registry):
    """Review Focus #1：第一源返回 price=0 → validate 拒绝 → 落到第二源。"""
    bad = _quote(price=0.0)          # 163806 语义
    good = _quote(price=1.627)       # etf88 估值语义
    svc, sources = quote_svc_with_mock_registry
    sources[0].fetch_single = AsyncMock(return_value=bad)
    sources[1].fetch_single = AsyncMock(return_value=good)
    q = await svc.fetch_single(_fund_asset("007605"))
    assert q.price == 1.627
    assert sources[0].validate_called is True  # 或用 spy 断言 validate 被调用


async def test_cached_daily_nav_entry_maps_to_data_kind(quote_svc_with_mock_registry):
    """Review Focus #3：旧缓存 extra['data_type']='daily_nav' 条目读回正常。"""
    svc, _ = quote_svc_with_mock_registry
    legacy = _quote(price=1.0).model_dump()
    legacy["extra"] = {"data_type": "daily_nav"}
    svc._cache.async_get = AsyncMock(return_value=legacy)
    q = await svc.fetch_single(_fund_asset("007605"))
    assert q.data_kind is DataKind.DAILY_NAV


async def test_schema_failure_counter_alerts_after_three(quote_svc_with_mock_registry):
    """Review Focus #5：同源连续 schema 失败 ≥3 → error 级日志（caplog 断言）。"""
    svc, sources = quote_svc_with_mock_registry
    sources[0].fetch_single = AsyncMock(return_value=_quote(price=0.0))
    for _ in range(3):
        await svc.fetch_single(_fund_asset("007605"))
    assert any(r.levelname == "ERROR" for r in caplog.records)  # caplog fixture 注入
```

（`quote_svc_with_mock_registry` / `_quote` / `_fund_asset` 为本文件既有/新建 helper；实现者按文件现有 fixture 风格命名，保持一致。）

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_quote_service.py -v`
Expected: FAIL — 构造签名不含 registry；新用例方法不存在

- [ ] **Step 3: 实现重写**

`QuoteService` 新核心（完整替换 `__init__`/`fetch_single`/`fetch_all`，删除 `_fetch_fund_single`/`_fetch_from_priority_sources`/`_fetch_from_fund_nav`/`_fetch_fund_from_source`/`_fetch_from_sources`/`_fetch_fund_from_source`/`_fetch_global_batch`）：

```python
    def __init__(self, cache, config, http_client, cache_strategy, registry: SourceRegistry):
        self._cache = cache
        self._config = config
        self._http_client = http_client
        self._cache_strategy = cache_strategy
        self._registry = registry
        self._schema_failures: dict[str, int] = {}  # source.name -> 连续 schema 失败数

    def _map_legacy_data_type(self, data: dict) -> Quote:
        """旧缓存 extra['data_type'] → data_kind（spec §6 兼容）。"""
        if "data_kind" not in data and data.get("extra", {}).get("data_type") == "daily_nav":
            data = {**data, "data_kind": DataKind.DAILY_NAV}
        return Quote(**data)

    async def _fetch_via_chain(self, asset: Asset) -> Quote | None:
        for source in await self._registry.candidates(asset):
            try:
                quote = await source.fetch_single(asset)
            except Exception as e:
                logger.warning(f"Source {source.name} failed for {asset.code}: {e}")
                if not self._config.datasource.fallback_enabled:
                    raise
                continue
            if quote is None or not source.validate(quote):
                self._note_schema_failure(source, asset)
                continue
            self._schema_failures.pop(source.name, None)
            return await self._save_quote(quote, source.name)
        return None

    def _note_schema_failure(self, source, asset) -> None:
        n = self._schema_failures.get(source.name, 0) + 1
        self._schema_failures[source.name] = n
        if n >= 3:
            logger.error(f"Source {source.name} returned invalid quotes {n}x in a row — upstream changed?")
        else:
            logger.warning(f"Source {source.name} invalid quote for {asset.code} (streak {n})")
```

`fetch_single`：缓存命中 → `_map_legacy_data_type`；未命中 → `_fetch_via_chain`。
`fetch_all`：缓存分组 → 未命中资产按「同一候选链分组」聚合：`chain_key = tuple(s.name for s in candidates)` 分组，组内先 `sources[0].fetch_all(group)`，validate 过滤，缺失资产逐级用下一源的 `fetch_all` 补（复刻现 fund 兜底语义但通用化）；异常同 `_fetch_via_chain` 处理。
`_save_quote`：TTL 规则改为 `data_kind == DataKind.DAILY_NAV and ttl < 3600 → 3600`（等价旧 `extra.data_type` 判断）。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `python -m pytest tests/unit/test_quote_service.py -v && python -m pytest -q`
Expected: 全部 passed；全量绿（此任务暂不删 container 旧装配——`container.py` 还在传 sources/fund_source 会炸，**本步骤同时把 container.quote_service 的构造临时改为 registry 形态**，Task 8 再完善 etf88 注册）

container 临时改动（Task 8 会覆盖）：

```python
            from ..services.quote_registry import SourceRegistry
            registry = SourceRegistry(
                sources=[sina_source, eastmoney_source, fund_source],
                priority=self._config.datasource.quote_priority,
            )
            self._quote_service = QuoteService(
                cache=self.cache, config=self._config, http_client=self.http_client,
                cache_strategy=self.cache_strategy, registry=registry,
            )
```

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/services/quote_service.py fcli/core/container.py tests/unit/test_quote_service.py
git commit -m "refactor(quote): QuoteService as pure orchestrator over SourceRegistry"
```

---

### Task 7: `Etf88EstimateSource`

**Files:**
- Create: `fcli/services/scrapers/etf88_estimate_source.py`
- Modify: `fcli/core/config.py`（新增 `Etf88DataSource` 配置类 + `datasource.etf88` 字段 + `__all__`）
- Test: `tests/unit/test_etf88_estimate_source.py`

**Interfaces:**
- Consumes: Task 2 ABC、Task 1 DataKind。
- Produces: `Etf88EstimateSource(http_client: HttpClient, config: Settings)`，`name == "etf88"`，`data_kinds = {DataKind.ESTIMATE}`，`supports`: FUND → True。

**已侦察的接口事实（2026-10-30 实测，勿再探测）**：
- `GET https://www.etf88.com/fundcode/getfundguzhi?fundcode={code}` → 精确 1 条记录（免登录、带常规浏览器 UA 即可）
- 响应：`{"code":200,"successcode":1,"data":[...],"datalength":N,"page":1,"pagelength":200}`
- 记录字段（实测样本 007605）：`fundcode/fundname/gzdate("2026-10-30")/gztime("13:11")/gzprice("1.6270")/gzzf("0.06" 估算涨幅%)/sjzf("---" 实际涨幅，盘中未公布)/pld("---" 偏离度，盘中为 ---)/gzrisk_level("---")/gzrisk_reasons([])/using_alt_estimate(false)/strategy_type_name("权益被动型")`
- 盘中未公布字段值为字符串 `"---"`，解析必须防御

- [ ] **Step 1: 写失败测试**

```python
"""Etf88EstimateSource 测试（fixture 用真实响应结构）。"""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

from fcli.core.models import AssetType, DataKind, Market
from fcli.services.scrapers.etf88_estimate_source import Etf88EstimateSource

_VALID = {
    "code": 200, "successcode": 1, "datalength": 1, "page": 1,
    "data": [{
        "fundcode": "007605", "fundname": "嘉实沪深300红利低波动ETF联接A",
        "gzdate": "2026-10-30", "gztime": "13:11",
        "gzprice": "1.6270", "gzzf": "0.06", "sjzf": "---", "pld": "---",
        "gzrisk_level": "---", "gzrisk_reasons": [], "using_alt_estimate": False,
        "strategy_type_name": "权益被动型",
    }],
}


def _source(payload) -> Etf88EstimateSource:
    src = Etf88EstimateSource.__new__(Etf88EstimateSource)
    src._http_client = MagicMock()
    src._http_client.fetch = AsyncMock(return_value=payload)
    src._config = MagicMock()
    src._config.datasource.etf88.guzhi_url = "https://www.etf88.com/fundcode/getfundguzhi"
    return src


async def test_fetch_single_builds_estimate_quote():
    q = await _source(_VALID).fetch_single(_fund("007605"))
    assert q.price == 1.6270 and q.change_percent == 0.06
    assert q.data_kind is DataKind.ESTIMATE
    assert q.extra["strategy"] == "权益被动型"
    assert q.extra["alt_model"] is False
    assert q.update_time.date() == date(2026, 10, 30)  # 由 gzdate+gztime 构造


async def test_missing_record_returns_none():
    payload = {**_VALID, "data": [], "datalength": 0}
    assert await _source(payload).fetch_single(_fund("999999")) is None


async def test_unparseable_price_returns_none():
    """Review Focus #2：gzprice 异常值防御。"""
    bad = {**_VALID, "data": [{**_VALID["data"][0], "gzprice": "---"}]}
    assert await _source(bad).fetch_single(_fund("007605")) is None


async def test_stale_gzdate_returns_none():
    """估值日期过期视为无效（非交易日/停更防护）。"""
    stale = {**_VALID, "data": [{**_VALID["data"][0], "gzdate": "2026-01-01"}]}
    assert await _source(stale).fetch_single(_fund("007605")) is None
```

`_fund(code)` helper 构造 `Asset(code=code, api_code=code, name="x", market=Market.CN, type=AssetType.FUND)`。`stale` 判定阈值：gzdate 距今天 > 10 天视为失效（含春节长假）。

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_etf88_estimate_source.py -v`
Expected: FAIL — ModuleNotFoundError

- [ ] **Step 3: 实现**

```python
"""易天富盘中估算估值源（2026-10-30 调研实测接入，spec §3.5）.

接口：GET /fundcode/getfundguzhi?fundcode={code}，免登录，返回单条估算记录。
非官方接口：validate 失败自动落链到 fund_nav（fundgz 教训内建）。
"""

import asyncio
from datetime import date, datetime

from ...core.config import Settings
from ...core.interfaces.source import QuoteSourceABC
from ...core.models import Asset, DataKind, Quote
from ...infra.http_client import HttpClient
from ...utils.logger import quote_logger as logger

_STALE_DAYS = 10


def _parse_float(value) -> float | None:
    try:
        f = float(value)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None  # "---" 等哨兵值


class Etf88EstimateSource(QuoteSourceABC):
    data_kinds = {DataKind.ESTIMATE}

    def __init__(self, http_client: HttpClient, config: Settings):
        self._http_client = http_client
        self._config = config

    @property
    def name(self) -> str:
        return "etf88"

    async def supports(self, asset: Asset) -> bool:
        return asset.type == AssetType.FUND  # 顶部 import AssetType

    async def fetch_single(self, asset: Asset) -> Quote | None:
        url = self._config.datasource.etf88.guzhi_url
        data = await self._http_client.fetch(url, params={"fundcode": asset.code})
        if not isinstance(data, dict) or data.get("successcode") != 1:
            return None
        records = data.get("data") or []
        if not records:
            return None
        item = next((r for r in records if r.get("fundcode") == asset.code), records[0])

        price = _parse_float(item.get("gzprice"))
        gzdate = item.get("gzdate", "")
        gztime = item.get("gztime", "00:00")
        if price is None or not gzdate:
            return None
        try:
            d = datetime.strptime(f"{gzdate} {gztime}", "%Y-%m-%d %H:%M")
        except ValueError:
            return None
        if (date.today() - d.date()).days > _STALE_DAYS:
            return None

        change = _parse_float(item.get("gzzf")) or 0.0
        return Quote(
            code=asset.code,
            name=item.get("fundname") or asset.name,
            price=price,
            change_percent=change,
            update_time=d,
            market=asset.market,
            type=asset.type,
            data_kind=DataKind.ESTIMATE,
            extra={
                "deviation": item.get("pld"),          # 偏离度（盘后才有值）
                "risk_level": item.get("gzrisk_level"),
                "alt_model": bool(item.get("using_alt_estimate")),
                "strategy": item.get("strategy_type_name"),
                "estimate_date": gzdate,
            },
        )

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        results = await asyncio.gather(
            *[self.fetch_single(a) for a in assets], return_exceptions=True
        )
        quotes = []
        for asset, r in zip(assets, results, strict=True):
            if isinstance(r, Quote):
                quotes.append(r)
            elif isinstance(r, Exception):
                logger.warning(f"etf88 fetch_single failed for {asset.code}: {r}")
        return quotes
```

config（`fcli/core/config.py`）：仿 `GoldDataSource` 新增

```python
class Etf88DataSource(BaseSettings):
    """易天富估算估值源配置（非官方接口，spec §3.5）."""

    guzhi_url: str = Field(
        default="https://www.etf88.com/fundcode/getfundguzhi",
        description="易天富基金估算估值接口",
    )

    model_config = SettingsConfigDict(env_file=PROJECT_ENV_PATH, env_file_encoding="utf-8", extra="ignore")
```

`DataSourceConfig` 加 `etf88: Etf88DataSource = Field(default_factory=Etf88DataSource)`；`__all__` 加 `"Etf88DataSource"`；`quote_priority` 默认值改为 `["eastmoney", "sina", "etf88", "fund_nav"]`。

- [ ] **Step 4: 跑测试确认通过**

Run: `python -m pytest tests/unit/test_etf88_estimate_source.py -v`
Expected: 4 passed

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/services/scrapers/etf88_estimate_source.py fcli/core/config.py tests/unit/test_etf88_estimate_source.py
git commit -m "feat(quote): add Etf88EstimateSource for intraday fund estimates"
```

---

### Task 8: container 注册 etf88 + 全链装配

**Files:**
- Modify: `fcli/core/container.py`（quote_service property）
- Test: `tests/unit/test_container_quote_wiring.py`

**Interfaces:**
- Consumes: Task 6 `QuoteService(registry=...)`、Task 7 `Etf88EstimateSource`。
- Produces: `container.quote_service` 装配 4 源注册表；`fund_nav` 实例与 `etf_premium_service` 共享（现状保持）。

- [ ] **Step 1: 写失败测试**

```python
"""container quote_service 装配测试。"""

from fcli.core.container import Container


async def test_quote_service_registry_contains_all_four_sources():
    c = Container()
    svc = c.quote_service
    names = {s.name for s in svc._registry._sources}
    assert names == {"eastmoney", "sina", "etf88", "fund_nav"}


async def test_fund_nav_instance_shared_with_etf_premium():
    c = Container()
    q = c.quote_service
    ep = c.etf_premium_service
    # 共享同一 FundNavQuoteSource 实例（fetch_base_nav 依赖保全）
    fund_in_registry = next(s for s in q._registry._sources if s.name == "fund_nav")
    assert fund_in_registry is ep._scraper._fund_nav_source
```

（第二条断言的属性路径以 `ETFPremiumScraper` 实际持有 fund_nav_source 的字段名为准——实现时先读 `etf_premium_service.py`/`etf_premium_scraper.py` 确认，字段名不符则改断言不改产品代码。）

- [ ] **Step 2: 跑测试确认失败**

Run: `python -m pytest tests/unit/test_container_quote_wiring.py -v`
Expected: FAIL — registry 中无 etf88

- [ ] **Step 3: 实现装配**

`container.quote_service` property 最终形态：

```python
    @property
    def quote_service(self) -> QuoteService:
        if self._quote_service is None:
            from ..services.quote_registry import SourceRegistry
            from ..services.quote_service import QuoteService
            from ..services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
            from ..services.scrapers.etf88_estimate_source import Etf88EstimateSource
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource
            from ..services.scrapers.sina_quote_source import SinaQuoteSource

            fund_source = FundNavQuoteSource(http_client=self.http_client, config=self._config)
            registry = SourceRegistry(
                sources=[
                    EastmoneyQuoteSource(http_client=self.http_client, config=self._config),
                    SinaQuoteSource(http_client=self.http_client, config=self._config),
                    Etf88EstimateSource(http_client=self.http_client, config=self._config),
                    fund_source,
                ],
                priority=self._config.datasource.quote_priority,
            )
            self._quote_service = QuoteService(
                cache=self.cache,
                config=self._config,
                http_client=self.http_client,
                cache_strategy=self.cache_strategy,
                registry=registry,
            )
        return self._quote_service
```

`etf_premium_service` property 现构自建 `FundNavQuoteSource`——改为复用 `self.quote_service` 链上的 fund 实例：最简单做法是给 `etf_premium_service` property 提取模块级惰性单例或从 registry 取 `name=="fund_nav"` 的实例传入（保持共享事实）。选 registry 取实例方案，避免二次构造。

- [ ] **Step 4: 跑测试 + CLI 冒烟**

```bash
python -m pytest -q
python run.py watchlist ls && python run.py 2>&1 | tail -15
```

Expected: 全量绿；自选行情正常（场外基金显示估值或净值）

- [ ] **Step 5: ruff + 提交**

```bash
ruff check --fix && ruff format
git add fcli/core/container.py tests/unit/test_container_quote_wiring.py
git commit -m "feat(quote): wire 4-source registry in container"
```

---

### Task 9: 展示层 ESTIMATE 标注 + 文档同步

**Files:**
- Modify: `fcli/utils/quote_presenter.py`（watchlist 行情表格）
- Modify: `AGENTS.md` / `README.md`（架构段落 + 源清单）
- Test: `tests/unit/test_quote_presenter.py`（扩展）

**Interfaces:**
- Consumes: Task 1 `Quote.data_kind`、Task 7 extra 字段。

- [ ] **Step 1: 写失败测试**

在 `tests/unit/test_quote_presenter.py` 增加（沿用该文件既有构造 helper 风格）：

```python
def test_estimate_quote_name_annotated():
    """估算值必须带「估」标注，不得冒充净值（spec §3.5）。"""
    q = _make_quote(data_kind=DataKind.ESTIMATE, name="嘉实沪深300红利低波ETF联接A")
    table = QuotePresenter._build_watchlist_table([q])  # 以文件实际表格构建函数名为准
    rendered = "\n".join(seg.text for line in table.rows for seg in line)  # 或 console 导出
    assert "估" in rendered


def test_realtime_quote_not_annotated():
    q = _make_quote()
    table = QuotePresenter._build_watchlist_table([q])
    assert "估" not in "\n".join(seg.text for line in table.rows for seg in line)
```

（表格函数名/渲染断言方式以 `quote_presenter.py` 实际结构为准，可 console.capture；意图锁定：ESTIMATE 行可见「估」字标注。）

- [ ] **Step 2: 跑测试确认失败** → FAIL（无标注逻辑）

- [ ] **Step 3: 实现**

表格名称列渲染：`name + " [估]"` 当 `quote.data_kind is DataKind.ESTIMATE`；净值行现有「净值」标注逻辑若依赖 `extra["data_type"]`，改为 `data_kind`。

- [ ] **Step 4: 全量测试 + 冒烟**

```bash
python -m pytest -q && ruff check --fix && ruff format
python run.py 2>&1 | tail -15
```

- [ ] **Step 5: 文档 + 提交**

AGENTS.md：CLI Commands 无变化；"Available Stores" 无变化；在 File Structure 的 scrapers 段补 `etf88_estimate_source.py`，services 段补 `quote_registry.py`；README 架构图 Data Source 行补 `Etf88EstimateSource`、源优先序说明。

```bash
git add fcli/utils/quote_presenter.py tests/unit/test_quote_presenter.py AGENTS.md README.md
git commit -m "feat(quote): annotate ESTIMATE quotes and sync docs"
```

---

## 完成标准（全部任务的出口）

1. `python -m pytest -q` 全绿（基线 229 + 新增 ~25）
2. `python run.py`（自选行情）：场外基金显示盘中估值（带「估」）或落链显示净值；场内 ETF 实时价不变
3. `grep -rn "fund_source\|_fetch_global_batch\|_fetch_fund_single" fcli/` 零命中
4. 新增一个源的验证：本计划外若加新源，只需 1 类 + registry 注册 1 行 + priority 1 名（Task 8 结构已保证）
