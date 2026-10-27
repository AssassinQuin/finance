# 场外基金 ETF 代理盘中估值 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 对配置了代理 ETF 的场外基金,盘中以「基准净值 × (1+代理ETF今日涨跌幅)」合成估算净值,复刻 fundgz 下架前的盘中估值体验。

**Architecture:** 路由层合成。`QuoteService._fetch_fund_single` 对场外基金先调 `ProxyQuoteResolver` —— 有映射则取基准净值(`fund_nav_source`)+ 代理 ETF 实时(股票源)合成 `Quote(extra.data_type='proxy_nav')`;无映射或取数失败则兜底原净值源。零新数据源、零领域模型字段改动(只用 `Quote.extra`)。

**Tech Stack:** Python 3.10+, asyncio, Pydantic v2, Typer, pytest(asyncio_mode=auto), ruff(line-length 120), mypy strict。

## Global Constraints

- 项目语言/版本:Python 3.10+;类型注解必填(mypy `disallow_untyped_defs`)。
- 代码风格:ruff 规则 E/W/F/I/B/C4/UP,line-length 120;中文 docstring/注释;snake_case 函数,PascalCase 类。
- `AssetType` 枚举**无 ETF**;场内 ETF 的 `type` 也是 `AssetType.FUND`,场内外靠 `code_mapper.is_likely_listed` 区分。代理 ETF Asset 一律用 `code_mapper.create_asset(etf_code)` 构造(自动推断 market/api_code/type)。
- 时区:净值日期判断一律基于 CN 市场时区(`Asia/Shanghai`),用 `now_for_market(Market.CN)`;勿用裸 UTC 比较(净值 `x` 戳按 CN 交易日落点)。
- 外科手术:只动本计划列出的文件;不重构无关代码。
- 提交:`main` 分支开新分支 `feat/etf-proxy-mapping` 后再按 task 提交;每 task 末尾 commit。

---

## File Structure

| 文件 | 操作 | 责任 |
|---|---|---|
| `fcli/core/stores/proxy_map.py` | 新建 | `ProxyMapStore`:读写 `~/.fcli/fund_proxy.json`(原子写 + 损坏兜底) |
| `fcli/services/scrapers/fund_nav_quote_source.py` | 改 | 抽 `_parse_net_worth_trend`;新增 `fetch_base_nav`(防重复计算的基准净值) |
| `fcli/services/proxy_resolver.py` | 新建 | `ProxyQuoteResolver`:查映射 → 取基准+ETF实时 → 合成估算 Quote |
| `fcli/services/quote_service.py` | 改 | 构造加 `proxy_resolver`;场外基金路由接入;`proxy_nav` 短 TTL |
| `fcli/core/container.py` | 改 | 装配 store + resolver,注入 QuoteService;暴露 store |
| `fcli/utils/quote_presenter.py` | 改 | `_get_status_display` 识别 `proxy_nav` → 「估值」(yellow) |
| `fcli/commands/proxy.py` | 新建 | `fcli proxy set/list/rm` |
| `fcli/main.py` | 改 | 注册 proxy app |
| `tests/unit/test_proxy_map_store.py` | 新建 | ProxyMapStore 测试 |
| `tests/unit/test_fund_nav_quote_source.py` | 改 | 加 fetch_base_nav 测试(含防重复计算) |
| `tests/unit/test_proxy_resolver.py` | 新建 | 合成/降级测试 |
| `tests/unit/test_quote_service.py` | 改 | 加 proxy 路由测试 |
| `tests/unit/test_quote_presenter.py` | 改 | 加 proxy_nav 状态测试 |
| `tests/unit/test_proxy_cmd.py` | 新建 | proxy 命令测试 |

---

### Task 1: ProxyMapStore — 映射文件读写

**Files:**
- Create: `fcli/core/stores/proxy_map.py`
- Test: `tests/unit/test_proxy_map_store.py`

**Interfaces:**
- Produces: `ProxyMapStore(file_path: Path | None = None)`;async `get(code) -> str | None`、`set(code, etf_code) -> None`、`remove(code) -> bool`、`list_all() -> dict[str, str]`。默认文件 `~/.fcli/fund_proxy.json`,测试注入 `file_path`。

- [ ] **Step 1: Write failing tests**

```python
# tests/unit/test_proxy_map_store.py
"""ProxyMapStore 单元测试。"""
from pathlib import Path

import pytest

from fcli.core.stores.proxy_map import ProxyMapStore


@pytest.fixture
def store(tmp_path: Path) -> ProxyMapStore:
    return ProxyMapStore(file_path=tmp_path / "fund_proxy.json")


class TestProxyMapStore:
    async def test_get_missing_file_returns_none(self, store: ProxyMapStore):
        assert await store.get("000218") is None

    async def test_set_and_get_roundtrip(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        assert await store.get("000218") == "518800"

    async def test_set_overwrites(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        await store.set("000218", "159934")
        assert await store.get("000218") == "159934"

    async def test_remove_existing(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        assert await store.remove("000218") is True
        assert await store.get("000218") is None

    async def test_remove_missing_returns_false(self, store: ProxyMapStore):
        assert await store.remove("000218") is False

    async def test_list_all(self, store: ProxyMapStore):
        await store.set("000218", "518800")
        await store.set("003376", "511210")
        assert await store.list_all() == {"000218": "518800", "003376": "511210"}

    async def test_corrupt_json_returns_empty(self, tmp_path: Path):
        f = tmp_path / "fund_proxy.json"
        f.write_text("{not valid json", encoding="utf-8")
        store = ProxyMapStore(file_path=f)
        assert await store.list_all() == {}
        assert await store.get("000218") is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_proxy_map_store.py -v`
Expected: FAIL with `ModuleNotFoundError: fcli.core.stores.proxy_map`.

- [ ] **Step 3: Implement ProxyMapStore**

```python
# fcli/core/stores/proxy_map.py
"""场外基金 → 代理 ETF 映射存储 (~/.fcli/fund_proxy.json)。

独立于 watchlist:换 watchlist 不丢映射;可手编 JSON,也可由 ``fcli proxy`` 命令维护。
文件格式: ``{"mappings": {"000218": "518800", ...}}``。
损坏/缺失时返回空映射,不抛(R12 兜底)。
"""

import asyncio
import json
import os
import tempfile
from pathlib import Path


class ProxyMapStore:
    """fund_code → etf_code 映射的文件存储。"""

    def __init__(self, file_path: Path | None = None):
        self._file = file_path if file_path is not None else Path.home() / ".fcli" / "fund_proxy.json"
        self._dir = self._file.parent
        self._dir.mkdir(parents=True, exist_ok=True)

    def _read_sync(self) -> dict[str, str]:
        if not self._file.exists():
            return {}
        try:
            with open(self._file, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}
        mappings = data.get("mappings", {}) if isinstance(data, dict) else {}
        # 只保留 str→str,丢弃脏数据
        return {k: v for k, v in mappings.items() if isinstance(k, str) and isinstance(v, str)}

    def _write_sync(self, mappings: dict[str, str]) -> None:
        fd, tmp = tempfile.mkstemp(dir=self._dir, prefix="fund_proxy_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"mappings": mappings}, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self._file)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    async def get(self, code: str) -> str | None:
        return (await asyncio.to_thread(self._read_sync)).get(code)

    async def set(self, code: str, etf_code: str) -> None:
        mappings = await asyncio.to_thread(self._read_sync)
        mappings[code] = etf_code
        await asyncio.to_thread(self._write_sync, mappings)

    async def remove(self, code: str) -> bool:
        mappings = await asyncio.to_thread(self._read_sync)
        if code not in mappings:
            return False
        del mappings[code]
        await asyncio.to_thread(self._write_sync, mappings)
        return True

    async def list_all(self) -> dict[str, str]:
        return await asyncio.to_thread(self._read_sync)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_proxy_map_store.py -v`
Expected: PASS (7 passed).

- [ ] **Step 5: Commit**

```bash
git add fcli/core/stores/proxy_map.py tests/unit/test_proxy_map_store.py
git commit -m "feat(proxy): add ProxyMapStore for fund→ETF mapping file"
```

---

### Task 2: fund_nav_source 暴露 fetch_base_nav(防重复计算)

**Files:**
- Modify: `fcli/services/scrapers/fund_nav_quote_source.py`
- Test: `tests/unit/test_fund_nav_quote_source.py`(已存在,加用例)

**Interfaces:**
- Produces: 模块级 `NavPoint` dataclass `(nav: float, date: date)`;`FundNavQuoteSource.fetch_base_nav(asset) -> NavPoint | None` —— 返回最新但「非今日(CN)」的净值;若末条净值日 == CN 今日则退到前一条(防估值重复计算)。
- 内部重构:`_parse_net_worth_trend(text) -> list[dict] | None` 私有方法,`fetch_single` 与 `fetch_base_nav` 共用(DRY)。

- [ ] **Step 1: Add failing tests**

在 `tests/unit/test_fund_nav_quote_source.py` 顶部 import 区加:

```python
from datetime import date
from fcli.core.stores.proxy_map import ProxyMapStore  # noqa: F401  (保持现有 import 不动)
```

> 实际只需加:`from datetime import date` 与 `from fcli.services.scrapers.fund_nav_quote_source import FundNavQuoteSource, NavPoint`(若文件已 import FundNavQuoteSource 则只补 NavPoint)。先读文件确认现有 import,只追加缺的。

在文件末尾追加测试类(复用现有 `_make_source` / `_fund_asset` / `PINGZHONGDATA_OK` fixture;若 fixture 名不同,先读文件对齐):

```python
class TestFetchBaseNav:
    async def test_returns_latest_nav_and_date(self):
        src, _ = _make_source(PINGZHONGDATA_OK)
        base = await src.fetch_base_nav(_fund_asset())
        assert base is not None
        assert base.nav == 1.3769  # trend 末条 y
        # 末条 x=1784476800000 → CN 日期
        assert base.date == date(2026, 7, 16)  # 按 PINGZHONGDATA_OK 的实际 x 戳填(见 Step 3 校验)

    async def test_falls_back_to_prev_when_latest_is_today(self):
        # 构造末条为「今日(CN)」的 trend → 应退到倒数第二条
        from fcli.utils.time_util import now_for_market
        from fcli.core.models.base import Market
        from datetime import timezone
        from zoneinfo import ZoneInfo

        cn_today_ms = int(
            now_for_market(Market.CN).replace(tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000
        )
        text = (
            'var fS_name = "测试";\n'
            "var Data_netWorthTrend = ["
            '{"x":1784304000000,"y":1.3770,"equityReturn":0.01,"unitMoney":""},'
            f'{{"x":{cn_today_ms},"y":1.3800,"equityReturn":0.21,"unitMoney":""}}'
            "];\n"
            "var Data_ACWorthTrend = [];"
        )
        src, _ = _make_source(text)
        base = await src.fetch_base_nav(_fund_asset())
        assert base is not None
        assert base.nav == 1.3770  # 退到倒数第二条,不用今日的 1.3800

    async def test_html_error_returns_none(self):
        src, _ = _make_source(HTML_ERROR)
        assert await src.fetch_base_nav(_fund_asset()) is None
```

> 注:`base.date == date(2026, 7, 16)` 的具体期望值需对齐 `PINGZHONGDATA_OK` 里 `1784476800000` 的 CN 日期。实现后 Step 4 跑通时若日期不符,以实际 CN 解析日期修正断言(此处 `1784476800000` = 2026-07-16 16:00 UTC = 2026-07-17 00:00 CN,故 CN 日期为 `date(2026,7,17)`)。**最终断言写 `date(2026, 7, 17)`。**

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_fund_nav_quote_source.py::TestFetchBaseNav -v`
Expected: FAIL with `AttributeError: 'FundNavQuoteSource' object has no attribute 'fetch_base_nav'` / `cannot import name 'NavPoint'`。

- [ ] **Step 3: Implement — refactor + add fetch_base_nav**

修改 `fcli/services/scrapers/fund_nav_quote_source.py`:

顶部 import 补:
```python
from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo
```
并在 `from ...core.models import Asset, Quote` 行补 `Market`(用于 now_for_market)。补 `from ...utils.time_util import now_for_market`(保留现有 `utcnow`)。

模块级(正则定义之后)加:
```python
_CN_TZ = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True)
class NavPoint:
    """基准净值点(防重复计算后选取)。"""

    nav: float
    date: date  # CN 市场日期
```

在 `FundNavQuoteSource` 类内,把 `fetch_single` 里解析 trend 的逻辑抽成私有方法,并新增 `fetch_base_nav`:

```python
    def _parse_net_worth_trend(self, text: str) -> list[dict] | None:
        """从 pingzhongdata 文本解析 Data_netWorthTrend 数组。"""
        if "Data_netWorthTrend" not in text:
            return None
        match = _NET_WORTH_RE.search(text)
        if not match:
            return None
        try:
            trend = json.loads(match.group(1))
        except json.JSONDecodeError:
            return None
        return trend if trend else None

    async def fetch_base_nav(self, asset: Asset) -> NavPoint | None:
        """取最新但「非今日(CN)」的单位净值,作为估值基准。

        防重复计算:pingzhongdata 盘后可能已更新当日净值,若直接用它作基准,
        会把「今日涨跌」在基准里算一遍、再在代理 ETF 涨跌里算一遍。
        故末条净值日 == CN 今日时,退到倒数第二条。
        """
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)
        if not text or not isinstance(text, str):
            return None
        trend = self._parse_net_worth_trend(text)
        if not trend:
            return None

        today_cn = now_for_market(Market.CN).date()
        for item in reversed(trend):
            ts_ms = item.get("x")
            nav = item.get("y")
            if not isinstance(ts_ms, int | float) or nav is None:
                continue
            item_date = datetime.fromtimestamp(ts_ms / 1000, tz=_CN_TZ).date()
            if item_date < today_cn:
                return NavPoint(nav=float(nav), date=item_date)
        return None
```

把现有 `fetch_single` 内联的 trend 解析替换为调用 `self._parse_net_worth_trend(text)`(行为不变):

```python
    async def fetch_single(self, asset: Asset) -> Quote | None:
        url = self._config.datasource.fund.nav_api_url.format(code=asset.code)
        text = await self._http_client.fetch(url, text_mode=True)

        if not text or not isinstance(text, str):
            return None
        trend = self._parse_net_worth_trend(text)
        if not trend:
            logger.debug(f"fund_nav: 无净值数据 {asset.code}")
            return None

        latest = trend[-1]
        nav = latest.get("y")
        if nav is None:
            return None
        change = latest.get("equityReturn")
        ts_ms = latest.get("x")
        update_time = (
            datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
            if isinstance(ts_ms, int | float)
            else utcnow()
        )

        name_match = _NAME_RE.search(text)
        name = name_match.group(1) if name_match else asset.name

        return Quote(
            code=asset.code,
            name=name,
            price=float(nav),
            change_percent=float(change) if change is not None else 0.0,
            update_time=update_time,
            market=asset.market,
            type=asset.type,
            extra={"data_type": self.DATA_TYPE},
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_fund_nav_quote_source.py -v`
Expected: PASS(原有用例 + 新增 3 用例全过)。若 `test_returns_latest_nav_and_date` 的日期断言不符,按实际 CN 解析修正为 `date(2026, 7, 17)`。

- [ ] **Step 5: Commit**

```bash
git add fcli/services/scrapers/fund_nav_quote_source.py tests/unit/test_fund_nav_quote_source.py
git commit -m "feat(fund-nav): expose fetch_base_nav with anti-double-counting"
```

---

### Task 3: ProxyQuoteResolver — 合成估算 Quote

**Files:**
- Create: `fcli/services/proxy_resolver.py`
- Test: `tests/unit/test_proxy_resolver.py`

**Interfaces:**
- Consumes: `ProxyMapStore`(Task 1)、`FundNavQuoteSource.fetch_base_nav`(Task 2)、`list[QuoteSourceABC]` + `Settings`。
- Produces: `ProxyQuoteResolver(proxy_map_store, fund_nav_source, sources, config)`;`async resolve_single(asset: Asset) -> Quote | None`、`async resolve_all(assets) -> list[Quote]`。返回的 `Quote.extra = {"data_type": "proxy_nav", "proxy_etf": <code>, "base_nav": <float>, "base_nav_date": <iso>}`。

- [ ] **Step 1: Write failing tests**

```python
# tests/unit/test_proxy_resolver.py
"""ProxyQuoteResolver 合成与降级测试。"""
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from fcli.core.models import Asset, AssetType, Market, Quote
from fcli.core.stores.proxy_map import ProxyMapStore
from fcli.services.proxy_resolver import ProxyQuoteResolver
from fcli.services.scrapers.fund_nav_quote_source import NavPoint
from datetime import date


def _fund_asset(code: str = "000218") -> Asset:
    return Asset(code=code, api_code=code, name="黄金联接", market=Market.CN, type=AssetType.FUND)


def _etf_quote(change: float = -0.8) -> Quote:
    return Quote(
        code="518800", name="黄金ETF", price=5.123, change_percent=change,
        update_time=datetime(2026, 7, 27, 14, 30, tzinfo=timezone.utc),
        market=Market.CN, type=AssetType.FUND,
    )


def _make_resolver(store_get="518800", base_nav=3.1908, base_date=date(2026, 7, 23), etf_quote=None):
    store = MagicMock(spec=ProxyMapStore)
    store.get = AsyncMock(return_value=store_get)

    fund_nav = MagicMock()
    fund_nav.fetch_base_nav = AsyncMock(
        return_value=None if base_nav is None else NavPoint(nav=base_nav, date=base_date)
    )

    src = MagicMock()
    src.name = "eastmoney"
    src.fetch_single = AsyncMock(return_value=etf_quote if etf_quote is not None else _etf_quote())

    config = MagicMock()
    config.datasource.quote_priority = ["eastmoney"]
    return ProxyQuoteResolver(store, fund_nav, [src], config), store, fund_nav, src


class TestResolveSingle:
    async def test_synthesizes_estimated_nav(self):
        r, _, _, _ = _make_resolver(base_nav=3.1908, etf_quote=_etf_quote(change=-0.8))
        q = await r.resolve_single(_fund_asset())
        assert q is not None
        assert q.code == "000218"                      # 保持基金 code
        assert q.change_percent == -0.8                 # 代理 ETF 实时涨跌
        assert round(q.price, 4) == round(3.1908 * (1 - 0.008), 4)  # ≈ 3.1653
        assert q.extra["data_type"] == "proxy_nav"
        assert q.extra["proxy_etf"] == "518800"
        assert q.extra["base_nav"] == 3.1908
        assert q.type == AssetType.FUND

    async def test_no_mapping_returns_none(self):
        r, _, _, _ = _make_resolver(store_get=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_base_nav_missing_returns_none(self):
        r, _, _, _ = _make_resolver(base_nav=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_etf_quote_missing_returns_none(self):
        r, _, _, _ = _make_resolver(etf_quote=None)
        assert await r.resolve_single(_fund_asset()) is None

    async def test_etf_price_zero_skipped_returns_none(self):
        zero_q = _etf_quote()
        zero_q.price = 0.0  # 非交易/停牌
        r, _, _, _ = _make_resolver(etf_quote=zero_q)
        assert await r.resolve_single(_fund_asset()) is None


class TestResolveAll:
    async def test_returns_only_resolved(self):
        r, _, _, _ = _make_resolver()
        assets = [_fund_asset("000218"), _fund_asset("003376")]
        # 第二只无映射
        r._store.get = AsyncMock(side_effect=["518800", None])
        results = await r.resolve_all(assets)
        assert len(results) == 1
        assert results[0].code == "000218"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_proxy_resolver.py -v`
Expected: FAIL with `ModuleNotFoundError: fcli.services.proxy_resolver`。

- [ ] **Step 3: Implement ProxyQuoteResolver**

```python
# fcli/services/proxy_resolver.py
"""场外基金 ETF 代理盘中估值合成器。

fundgz 实时估值下架后,对配置了代理 ETF 的场外基金:
  估算净值 = 基准净值 × (1 + 代理ETF今日涨跌幅)
合成 Quote 标记 ``extra.data_type='proxy_nav'``,由 quote_service 路由调用。
无映射 / 基准缺失 / 代理行情缺失 → 返回 None,交回 quote_service 兜底净值源(R12)。
"""

from __future__ import annotations

from ..core.code_mapper import code_mapper
from ..core.config import Settings
from ..core.interfaces.source import QuoteSourceABC
from ..core.models import Asset, Quote
from ..core.stores.proxy_map import ProxyMapStore
from ..utils.logger import quote_logger as logger

PROXY_DATA_TYPE = "proxy_nav"


class ProxyQuoteResolver:
    """基金 → 代理 ETF 估算净值合成。"""

    def __init__(
        self,
        proxy_map_store: ProxyMapStore,
        fund_nav_source: QuoteSourceABC,
        sources: list[QuoteSourceABC],
        config: Settings,
    ) -> None:
        self._store = proxy_map_store
        self._fund_nav = fund_nav_source
        self._sources = sources
        self._config = config

    async def resolve_single(self, asset: Asset) -> Quote | None:
        etf_code = await self._store.get(asset.code)
        if not etf_code:
            return None
        try:
            base = await self._fund_nav.fetch_base_nav(asset)
            if base is None or base.nav <= 0:
                logger.warning(f"proxy: 基准净值缺失 {asset.code}")
                return None
            etf_quote = await self._fetch_etf_quote(etf_code)
            if etf_quote is None:
                logger.warning(f"proxy: 代理ETF行情缺失 {asset.code} → {etf_code}")
                return None
        except Exception as e:  # R12: 降级,不抛
            logger.warning(f"proxy resolve_single 失败 {asset.code}: {e}")
            return None
        return self._synthesize(asset, etf_code, base.nav, base.date, etf_quote)

    async def resolve_all(self, assets: list[Asset]) -> list[Quote]:
        """逐个解析。场外基金数量少,正确性优先(YAGNI,不做 ETF 去重批量)。"""
        results: list[Quote] = []
        for asset in assets:
            q = await self.resolve_single(asset)
            if q is not None:
                results.append(q)
        return results

    async def _fetch_etf_quote(self, etf_code: str) -> Quote | None:
        """按 quote_priority 取代理 ETF 实时行情,首个 price>0 的胜出。"""
        etf_asset = code_mapper.create_asset(etf_code)
        source_map = {s.name: s for s in self._sources}
        for name in self._config.datasource.quote_priority:
            source = source_map.get(name)
            if source is None:
                continue
            try:
                q = await source.fetch_single(etf_asset)
            except Exception as e:
                logger.warning(f"proxy: 源 {name} 取 {etf_code} 失败: {e}")
                continue
            if q is not None and q.price > 0:
                return q
        return None

    @staticmethod
    def _synthesize(
        asset: Asset, etf_code: str, base_nav: float, base_date, etf_quote: Quote
    ) -> Quote:
        change = etf_quote.change_percent
        est_price = round(base_nav * (1 + change / 100), 4)
        return Quote(
            code=asset.code,
            name=asset.name,
            price=est_price,
            change_percent=change,
            update_time=etf_quote.update_time,
            market=asset.market,
            type=asset.type,
            extra={
                "data_type": PROXY_DATA_TYPE,
                "proxy_etf": etf_code,
                "base_nav": base_nav,
                "base_nav_date": base_date.isoformat(),
            },
        )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_proxy_resolver.py -v`
Expected: PASS (6 passed).

- [ ] **Step 5: Commit**

```bash
git add fcli/services/proxy_resolver.py tests/unit/test_proxy_resolver.py
git commit -m "feat(proxy): add ProxyQuoteResolver to synthesize estimated nav"
```

---

### Task 4: QuoteService 路由接入 + 60s 短缓存

**Files:**
- Modify: `fcli/services/quote_service.py`(构造、`_fetch_fund_single`、`_save_quote`)
- Modify: `tests/unit/test_quote_service.py`(已存在,加用例)

**Interfaces:**
- Consumes: `ProxyQuoteResolver`(Task 3,可选注入)。
- 修改:`QuoteService.__init__` 加 `proxy_resolver: ProxyQuoteResolver | None = None`;场外基金分支先 `proxy_resolver.resolve_single`;`_save_quote` 对 `data_type == 'proxy_nav'` 强制 `ttl = 60`。

- [ ] **Step 1: Add failing tests**

先读 `tests/unit/test_quote_service.py`,复用其 `_asset` / `_quote` / `_make_service` fixture。在文件末尾追加:

```python
class TestProxyRouting:
    async def test_otc_with_proxy_uses_resolver(self):
        resolver = MagicMock()
        resolver.resolve_single = AsyncMock(
            return_value=_quote("000218", 3.165, data_type="proxy_nav")
        )
        svc = _make_service()  # 现有 fixture
        svc._proxy_resolver = resolver  # type: ignore[attr-defined]
        q = await svc.fetch_single(_asset("000218"))
        assert q is not None
        assert q.extra["data_type"] == "proxy_nav"
        resolver.resolve_single.assert_awaited_once()

    async def test_otc_no_resolver_falls_back_to_nav(self):
        fund_single = AsyncMock(return_value=_quote("000218", 3.19, data_type="daily_nav"))
        svc = _make_service(fund_single=fund_single)
        assert svc._proxy_resolver is None  # type: ignore[attr-defined]
        q = await svc.fetch_single(_asset("000218"))
        assert q is not None
        assert q.extra["data_type"] == "daily_nav"
        fund_single.assert_awaited_once()

    async def test_proxy_resolve_none_falls_back_to_nav(self):
        resolver = MagicMock()
        resolver.resolve_single = AsyncMock(return_value=None)
        fund_single = AsyncMock(return_value=_quote("000218", 3.19, data_type="daily_nav"))
        svc = _make_service(fund_single=fund_single)
        svc._proxy_resolver = resolver  # type: ignore[attr-defined]
        q = await svc.fetch_single(_asset("000218"))
        assert q is not None
        assert q.extra["data_type"] == "daily_nav"

    async def test_proxy_nav_cache_ttl_is_60(self):
        # proxy_nav 必须短缓存(盘中实时),不走 daily_nav 的 3600
        resolver = MagicMock()
        resolver.resolve_single = AsyncMock(
            return_value=_quote("000218", 3.165, data_type="proxy_nav")
        )
        cache = MagicMock()
        cache.async_get = AsyncMock(return_value=None)
        cache.async_set = AsyncMock()
        strategy = MagicMock()
        strategy.get_ttl.return_value = 9999  # 即便策略给长,proxy_nav 也要压到 60
        from fcli.services.quote_service import QuoteService
        config = MagicMock()
        config.datasource.quote_priority = ["eastmoney"]
        config.datasource.fallback_enabled = True
        svc = QuoteService(cache=cache, config=config, http_client=MagicMock(),
                           cache_strategy=strategy, sources=[], fund_source=MagicMock(),
                           proxy_resolver=resolver)
        await svc.fetch_single(_asset("000218"))
        # 取最后一次 async_set 的 ttl 参数
        _, kwargs = cache.async_set.call_args
        assert kwargs.get("ttl", cache.async_set.call_args.args[-1]) == 60
```

> 若 `_make_service` 未透传 `proxy_resolver`,本步骤会改 `quote_service.py` 让构造接受它;`_make_service` 默认 `proxy_resolver=None`,故 `test_otc_no_resolver...` 成立。

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_quote_service.py::TestProxyRouting -v`
Expected: FAIL(构造无 `proxy_resolver` 参数 / `_proxy_resolver` 属性不存在)。

- [ ] **Step 3: Modify QuoteService**

`fcli/services/quote_service.py`:

3a. import 顶部加:
```python
from ..services.proxy_resolver import ProxyQuoteResolver
```

3b. `__init__` 签名与赋值:
```python
    def __init__(
        self,
        cache: CacheABC,
        config: Settings,
        http_client: HttpClient,
        cache_strategy: CacheStrategyBase,
        sources: list[QuoteSourceABC] | None = None,
        fund_source: QuoteSourceABC | None = None,
        proxy_resolver: ProxyQuoteResolver | None = None,
    ):
        self._cache = cache
        self._config = config
        self._http_client = http_client
        self._cache_strategy = cache_strategy
        self._sources = sources or []
        self._fund_source = fund_source
        self._proxy_resolver = proxy_resolver
```

3c. `_fetch_fund_single` 改为:场外分支先走 resolver。
```python
    async def _fetch_fund_single(self, asset: Asset) -> Quote | None:
        """基金行情路由: 场内ETF/LOF走股票源(实时); 场外先查代理ETF估值, 兜底净值源。"""
        if code_mapper.is_likely_listed(asset.code):
            quote = await self._fetch_from_priority_sources(asset)
            if quote and quote.price > 0:
                return quote
            # 股票源无数据或 price<=0(如 163806 实为场外债基) → 兜底净值源
            return await self._fetch_from_fund_nav(asset)

        # 场外: 有代理映射则合成估值, 失败/无映射兜底净值源
        if self._proxy_resolver is not None:
            try:
                proxy_quote = await self._proxy_resolver.resolve_single(asset)
            except Exception as e:
                logger.warning(f"proxy_resolver failed for {asset.code}: {e}")
                proxy_quote = None
            if proxy_quote is not None:
                return await self._save_quote(proxy_quote, "proxy_resolver")
        return await self._fetch_from_fund_nav(asset)
```

3d. `_save_quote` 加 proxy_nav 短 TTL 分支(在现有 daily_nav 分支之后):
```python
    async def _save_quote(self, quote: Quote, source_name: str) -> Quote:
        ttl = self._cache_strategy.get_ttl(quote.type, quote.market)
        # 日净值一天只更新一次, 不用盘中短 TTL
        if quote.extra.get("data_type") == "daily_nav" and ttl < 3600:
            ttl = 3600
        # 代理估值是盘中实时的, 强制短 TTL, 否则盘中不刷新
        if quote.extra.get("data_type") == "proxy_nav" and ttl > 60:
            ttl = 60
        cache_key = f"quote:{quote.code}"
        await self._cache.async_set(cache_key, self._quote_to_dict(quote), ttl)
        logger.info(
            "Quote fetched",
            LogContext(
                operation="fetch_quote",
                code=quote.code,
                market=quote.market.value,
                source=source_name,
                cache_hit=False,
            ),
        )
        return quote
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_quote_service.py -v`
Expected: PASS(原有 + 新增 4 用例)。

- [ ] **Step 5: Commit**

```bash
git add fcli/services/quote_service.py tests/unit/test_quote_service.py
git commit -m "feat(quote): route OTC funds via proxy resolver with 60s cache"
```

---

### Task 5: Container 装配

**Files:**
- Modify: `fcli/core/container.py`

**Interfaces:**
- Produces: `Container.proxy_map_store` 属性;`QuoteService` 装配时注入 `ProxyQuoteResolver`(共享现有 sina/eastmoney 源 + fund_source)。

- [ ] **Step 1: Write failing test**

新建 `tests/unit/test_container_proxy.py`:

```python
"""Container 装配 proxy resolver 的冒烟测试。"""
from fcli.core.container import Container


class TestContainerProxyWiring:
    def test_quote_service_has_proxy_resolver(self):
        c = Container()
        qs = c.quote_service
        assert qs._proxy_resolver is not None  # type: ignore[attr-defined]

    def test_proxy_map_store_singleton(self):
        c = Container()
        assert c.proxy_map_store is c.proxy_map_store
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_container_proxy.py -v`
Expected: FAIL(`_proxy_resolver is None` / 无 `proxy_map_store` 属性)。

- [ ] **Step 3: Wire into Container**

`fcli/core/container.py`:

3a. `__init__` 加字段(与其它 `_xxx = None` 并列):
```python
        self._proxy_map_store: ProxyMapStore | None = None
```
`TYPE_CHECKING` 块加:
```python
    from ..core.stores.proxy_map import ProxyMapStore
    from ..services.proxy_resolver import ProxyQuoteResolver
```

3b. 新增属性(放在 `storage` 属性之后):
```python
    @property
    def proxy_map_store(self) -> ProxyMapStore:
        if self._proxy_map_store is None:
            from ..core.stores.proxy_map import ProxyMapStore

            self._proxy_map_store = ProxyMapStore()
        return self._proxy_map_store
```

3c. `quote_service` 属性里装配 resolver 并注入。把现有构造改为:
```python
    @property
    def quote_service(self) -> QuoteService:
        if self._quote_service is None:
            from ..services.proxy_resolver import ProxyQuoteResolver
            from ..services.quote_service import QuoteService
            from ..services.scrapers.eastmoney_quote_source import EastmoneyQuoteSource
            from ..services.scrapers.fund_nav_quote_source import FundNavQuoteSource
            from ..services.scrapers.sina_quote_source import SinaQuoteSource

            sina_source = SinaQuoteSource(http_client=self.http_client, config=self._config)
            eastmoney_source = EastmoneyQuoteSource(http_client=self.http_client, config=self._config)
            fund_source = FundNavQuoteSource(http_client=self.http_client, config=self._config)
            stock_sources = [sina_source, eastmoney_source]
            proxy_resolver = ProxyQuoteResolver(
                proxy_map_store=self.proxy_map_store,
                fund_nav_source=fund_source,
                sources=stock_sources,
                config=self._config,
            )
            self._quote_service = QuoteService(
                cache=self.cache,
                config=self._config,
                http_client=self.http_client,
                cache_strategy=self.cache_strategy,
                sources=stock_sources,
                fund_source=fund_source,
                proxy_resolver=proxy_resolver,
            )
        return self._quote_service
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/unit/test_container_proxy.py -v`
Expected: PASS (2 passed)。

- [ ] **Step 5: Commit**

```bash
git add fcli/core/container.py tests/unit/test_container_proxy.py
git commit -m "feat(container): wire ProxyMapStore + ProxyQuoteResolver into QuoteService"
```

---

### Task 6: Presenter 识别 proxy_nav → 「估值」

**Files:**
- Modify: `fcli/utils/quote_presenter.py:71-79`(`_get_status_display`)
- Modify: `tests/unit/test_quote_presenter.py`(已存在,加用例)

**Interfaces:**
- Produces:`_get_status_display("proxy_nav")` → `("估值", "yellow")`。

- [ ] **Step 1: Add failing test**

先读 `tests/unit/test_quote_presenter.py` 对齐现有测试风格,末尾追加:

```python
class TestProxyNavStatus:
    def test_proxy_nav_shows_estimate(self):
        from fcli.utils.quote_presenter import QuotePresenter
        text, style = QuotePresenter._get_status_display("proxy_nav")
        assert text == "估值"
        assert style == "yellow"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_quote_presenter.py::TestProxyNavStatus -v`
Expected: FAIL(当前 proxy_nav 落入 `return "实时", "white"` 分支)。

- [ ] **Step 3: Modify presenter**

`fcli/utils/quote_presenter.py` 的 `_get_status_display`:
```python
    @staticmethod
    def _get_status_display(data_type: str | None) -> tuple[str, str]:
        """根据 quote.extra 的 data_type 返回状态文字与 rich style。

        daily_nav(日净值)→「净值」; proxy_nav(代理ETF盘中估值)→「估值」; 其余(实时价)→「实时」。
        """
        if data_type == "daily_nav":
            return "净值", "dim"
        if data_type == "proxy_nav":
            return "估值", "yellow"
        return "实时", "white"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/unit/test_quote_presenter.py -v`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add fcli/utils/quote_presenter.py tests/unit/test_quote_presenter.py
git commit -m "feat(presenter): show 「估值」 for proxy_nav data type"
```

---

### Task 7: proxy 命令 + 注册

**Files:**
- Create: `fcli/commands/proxy.py`
- Modify: `fcli/main.py`(注册 proxy app)
- Test: `tests/unit/test_proxy_cmd.py`

**Interfaces:**
- Produces:`fcli proxy set <fund_code> <etf_code>`、`fcli proxy list`、`fcli proxy rm <fund_code>`。命令调 `container.proxy_map_store`。

- [ ] **Step 1: Write failing tests**

```python
# tests/unit/test_proxy_cmd.py
"""fcli proxy 命令测试。"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.commands.proxy import _list, _rm, _set


@pytest.fixture
def mock_store():
    store = MagicMock()
    store.set = AsyncMock()
    store.remove = AsyncMock(return_value=True)
    store.list_all = AsyncMock(return_value={"000218": "518800"})
    with patch("fcli.commands.proxy.container") as mock_c:
        mock_c.proxy_map_store = store
        yield store


class TestProxySet:
    async def test_set_writes_mapping(self, mock_store):
        await _set("000218", "518800")
        mock_store.set.assert_awaited_once_with("000218", "518800")

    async def test_set_rejects_non_digit_etf(self, mock_store):
        with pytest.raises(Exception):  # typer.BadParameter
            await _set("000218", "abc")


class TestProxyList:
    async def test_list_prints_table_with_rows(self, mock_store):
        with patch("fcli.commands.proxy.console") as mock_console:
            await _list()
        mock_console.print.assert_called_once()
        table_arg = mock_console.print.call_args.args[0]
        assert len(table_arg.rows) == 1  # mock_store 返回 1 条映射


class TestProxyRm:
    async def test_rm_calls_remove(self, mock_store):
        await _rm("000218")
        mock_store.remove.assert_awaited_once_with("000218")

    async def test_rm_missing_warns(self, mock_store):
        mock_store.remove.return_value = False
        # 不抛即可
        await _rm("000218")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_proxy_cmd.py -v`
Expected: FAIL(`ModuleNotFoundError: fcli.commands.proxy`)。

- [ ] **Step 3: Implement proxy command**

```python
# fcli/commands/proxy.py
"""场外基金 → 代理 ETF 映射管理。

示例:
    fcli proxy set 000218 518800   # 国泰黄金ETF联接A → 黄金ETF
    fcli proxy list
    fcli proxy rm 000218
"""

from typing import Annotated

import typer
from rich.table import Table

from ..core.container import container
from ..utils.base_presenter import console
from ..utils.command import run_command

app = typer.Typer(help="场外基金代理 ETF 映射 (set/list/rm)", context_settings={"help_option_names": ["-h", "--help"]})


@app.callback(invoke_without_command=True)
def _callback(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        _print_help()


def _print_help() -> None:
    console.print("[dim]用法: fcli proxy set <基金代码> <ETF代码> | list | rm <基金代码>[/dim]")


def _validate_codes(fund_code: str, etf_code: str) -> None:
    if not (fund_code.isdigit() and len(fund_code) == 6):
        raise typer.BadParameter(f"基金代码需为 6 位数字,得到 '{fund_code}'")
    if not (etf_code.isdigit() and len(etf_code) == 6):
        raise typer.BadParameter(f"ETF代码需为 6 位数字,得到 '{etf_code}'")


@app.command("set")
def set_cmd(
    fund_code: Annotated[str, typer.Argument(help="场外基金代码 (6 位数字)")],
    etf_code: Annotated[str, typer.Argument(help="代理 ETF 代码 (6 位数字,场内)")],
) -> None:
    """设置/覆盖映射。"""
    _validate_codes(fund_code, etf_code)
    run_command(_set(fund_code, etf_code), "设置代理映射失败")


async def _set(fund_code: str, etf_code: str) -> None:
    await container.proxy_map_store.set(fund_code, etf_code)
    console.print(f"[green]✓[/green] {fund_code} → {etf_code}")


@app.command("list")
def list_cmd() -> None:
    """列出全部映射。"""
    run_command(_list(), "读取代理映射失败")


async def _list() -> None:
    mappings = await container.proxy_map_store.list_all()
    if not mappings:
        console.print("[dim]暂无代理映射 (fcli proxy set <基金> <ETF>)[/dim]")
        return
    table = Table(title="基金 → 代理ETF", box=None)
    table.add_column("基金代码", style="green")
    table.add_column("代理ETF")
    for fund, etf in sorted(mappings.items()):
        table.add_row(fund, etf)
    console.print(table)


@app.command("rm")
def rm_cmd(
    fund_code: Annotated[str, typer.Argument(help="要移除映射的基金代码")],
) -> None:
    """移除映射。"""
    run_command(_rm(fund_code), "移除代理映射失败")


async def _rm(fund_code: str) -> None:
    ok = await container.proxy_map_store.remove(fund_code)
    if ok:
        console.print(f"[green]✓[/green] 已移除 {fund_code}")
    else:
        console.print(f"[yellow]{fund_code} 无映射,无需移除[/yellow]")
```

- [ ] **Step 4: Register in main.py**

`fcli/main.py`:
```python
from .commands.proxy import app as proxy_app
```
（加到 import 区，与其它 `from .commands.xxx import app as xxx_app` 并列）

在 `app.add_typer(...)` 区追加:
```python
app.add_typer(proxy_app, name="proxy", help="场外基金代理ETF映射 (set/list/rm)")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/unit/test_proxy_cmd.py -v`
Expected: PASS (5 passed)。

- [ ] **Step 6: Commit**

```bash
git add fcli/commands/proxy.py fcli/main.py tests/unit/test_proxy_cmd.py
git commit -m "feat(proxy): add fcli proxy set/list/rm command"
```

---

### Task 8: 端到端验证 + lint/type

**Files:** 无新文件(验证步骤)。

- [ ] **Step 1: 配置一个真实映射**

```bash
python run.py proxy set 000218 518800   # 黄金联接 → 黄金ETF
python run.py proxy set 003376 511210   # 国开债 → 国开ETF
python run.py proxy list
```
Expected: list 输出两行映射。

- [ ] **Step 2: 观察盘中路由**

```bash
python run.py            # 默认 watchlist
```
Expected(交易时段):`000218` 行显示「估算净值 + 代理ETF实时涨跌幅 + 状态=估值(yellow)」;未配映射的场外基金仍显示「净值」(现状)。非交易时段取最近收盘涨幅,仍为合理近似。

- [ ] **Step 3: 验证降级**

```bash
python run.py proxy set 000218 999999   # 故意写无效 ETF
python run.py
```
Expected:`000218` 不抛错,warning 入日志,自动降级显示净值源数据(若可得);验证后 `python run.py proxy rm 000218` 清掉。

- [ ] **Step 4: 全量 lint / type / test**

```bash
ruff check fcli
ruff format fcli
mypy fcli
pytest
```
Expected: ruff/mypy 零错误;pytest 全绿。

- [ ] **Step 5: Commit(若有 format 修正)**

```bash
git add -A
git commit -m "chore(proxy): lint and format pass"
```

---

## Self-Review 结论

- **Spec 覆盖**:数据流(Task 3/4)、组件(Task 1-7 全部)、映射文件(Task 1)、合成公式+防重复计算(Task 2/3)、命令(Task 7)、缓存 60s(Task 4)、错误降级(Task 3/4/Step3)、测试(每 task)、验收标准(Task 8)——spec 每节均有 task 对应。
- **占位符**:无 TBD/TODO;每步含完整代码或确切命令。
- **类型一致**:`ProxyMapStore.get/set/remove/list_all`、`fetch_base_nav → NavPoint`、`resolve_single/resolve_all → Quote|None/list[Quote]`、`_get_status_display` 在各 task 间命名一致;`data_type='proxy_nav'` 全局一致。
- **修正项**:spec 第 5 节提及的 `AssetType.ETF` 在项目中不存在,计划统一改用 `code_mapper.create_asset(etf_code)`(自动推断为 `AssetType.FUND`),与项目既有场内 ETF 处理一致。
