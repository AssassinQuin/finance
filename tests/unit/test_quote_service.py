"""QuoteService 编排器测试（注册表架构）。

行为契约（继承自 A' 方案时代）：
- 场内 ETF/LOF 走股票源实时行情，成功时不触净值源
- 163806 类边界（场内段代码实为场外）：股票源无数据/price=0 → validate 拒绝 → 落净值源
- 场外基金不进股票源（supports 过滤），直接估值/净值源
- 日净值 data_kind 缓存 TTL 下限 3600，实时价沿用策略 TTL
- 旧缓存 extra["data_type"]="daily_nav" 兼容映射为 data_kind
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.core.code_mapper import code_mapper
from fcli.core.interfaces.source import QuoteSourceABC
from fcli.core.models import Asset, AssetType, DataKind, Market, Quote
from fcli.services.quote_registry import SourceRegistry
from fcli.services.quote_service import QuoteService


@pytest.fixture(autouse=True)
def _silence_quote_logger():
    """隔离 quote_service 内部 logger（LogContext 位置参数是既有问题，不在本次范围）。"""
    with patch("fcli.services.quote_service.logger"):
        yield


def _quote(code: str, price: float, data_type: str | None = None, data_kind: DataKind | None = None) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        change_percent=0.0,
        update_time=datetime(2026, 7, 21),
        market=Market.CN,
        type=AssetType.FUND,
        data_kind=data_kind
        if data_kind is not None
        else (DataKind.DAILY_NAV if data_type == "daily_nav" else DataKind.REALTIME),
        extra={"data_type": data_type} if data_type else {},
    )


def _asset(code: str, type_: AssetType = AssetType.FUND) -> Asset:
    return Asset(code=code, api_code=code, name=code, market=Market.CN, type=type_)


class _FakeSource(QuoteSourceABC):
    """真实 ABC 子类：validate 走默认规则（price>0），supports 可注入谓词。"""

    def __init__(self, name: str, supports=None, single=None, all_=None):
        self._name = name
        self._supports = supports  # None=全受理；callable(asset)->bool
        self._single = single or (lambda a: None)
        self._all = all_ or (lambda assets: [])
        self.fetch_single_calls: list[str] = []
        self.fetch_all_calls: list[list[str]] = []

    @property
    def name(self) -> str:
        return self._name

    async def supports(self, asset: Asset) -> bool:
        if self._supports is None:
            return True
        return self._supports(asset)

    async def fetch_single(self, asset: Asset) -> Quote | None:
        self.fetch_single_calls.append(asset.code)
        return self._single(asset)

    async def fetch_all(self, assets: list[Asset]) -> list[Quote]:
        self.fetch_all_calls.append([a.code for a in assets])
        return self._all(assets)


def _listed_only(asset: Asset) -> bool:
    """复刻股票源的场内判定（真实 code_mapper 规则）。"""
    return asset.type != AssetType.FUND or code_mapper.is_likely_listed(asset.code)


def _make_service(
    stock_single=None,
    fund_single=None,
    stock_all=None,
    fund_all=None,
    stock_supports=_listed_only,
):
    config = MagicMock()
    config.datasource.quote_priority = ["eastmoney", "fund_nav"]
    config.datasource.fallback_enabled = True

    cache = MagicMock()
    cache.async_get = AsyncMock(return_value=None)
    cache.async_set = AsyncMock()

    cache_strategy = MagicMock()
    cache_strategy.get_ttl = MagicMock(return_value=60)

    stock_source = _FakeSource("eastmoney", supports=stock_supports, single=stock_single, all_=stock_all)
    fund_source = _FakeSource(
        "fund_nav", supports=lambda a: a.type == AssetType.FUND, single=fund_single, all_=fund_all
    )

    registry = SourceRegistry([stock_source, fund_source], ["eastmoney", "fund_nav"])
    svc = QuoteService(
        cache=cache,
        config=config,
        http_client=MagicMock(),
        cache_strategy=cache_strategy,
        registry=registry,
    )
    return svc, stock_source, fund_source


class TestFundRoutingSingle:
    async def test_listed_etf_uses_stock_source_not_nav(self):
        svc, stock_src, fund_src = _make_service(stock_single=lambda a: _quote(a.code, 19.8))
        q = await svc.fetch_single(_asset("159612"))
        assert q is not None and q.price == 19.8
        assert stock_src.fetch_single_calls == ["159612"]
        assert fund_src.fetch_single_calls == []

    async def test_listed_prefix_but_otc_falls_back_to_nav(self):
        svc, _, fund_src = _make_service(
            stock_single=lambda a: None,
            fund_single=lambda a: _quote(a.code, 1.24, "daily_nav"),
        )
        q = await svc.fetch_single(_asset("163806"))
        assert q is not None and q.price == 1.24
        assert q.data_kind is DataKind.DAILY_NAV
        assert fund_src.fetch_single_calls == ["163806"]

    async def test_otc_fund_uses_nav_directly(self):
        # 003376 场外 → supports 过滤后股票源根本不在链上
        svc, stock_src, fund_src = _make_service(fund_single=lambda a: _quote(a.code, 1.37, "daily_nav"))
        q = await svc.fetch_single(_asset("003376"))
        assert q is not None and q.price == 1.37
        assert stock_src.fetch_single_calls == []
        assert fund_src.fetch_single_calls == ["003376"]

    async def test_listed_zero_price_falls_back_to_nav(self):
        # Review Focus #1：股票源返回 price=0 → validate 拒绝 → 落净值源
        svc, _, _ = _make_service(
            stock_single=lambda a: _quote(a.code, 0.0),
            fund_single=lambda a: _quote(a.code, 1.24, "daily_nav"),
        )
        q = await svc.fetch_single(_asset("163806"))
        assert q is not None and q.price == 1.24
        assert q.data_kind is DataKind.DAILY_NAV


class TestFundRoutingBatch:
    async def test_mixed_batch_routes_and_falls_back(self):
        def stock_all(assets):
            return [_quote("159612", 19.8)]  # 股票源只拿到 159612

        def fund_all(assets):
            return [_quote(a.code, 1.0, "daily_nav") for a in assets]

        svc, _, _ = _make_service(stock_all=stock_all, fund_all=fund_all)
        quotes = await svc.fetch_all([_asset("159612"), _asset("003376"), _asset("163806")])
        by_code = {q.code: q for q in quotes}
        assert set(by_code) == {"159612", "003376", "163806"}
        assert by_code["159612"].data_kind is DataKind.REALTIME
        assert by_code["003376"].data_kind is DataKind.DAILY_NAV
        assert by_code["163806"].data_kind is DataKind.DAILY_NAV

    async def test_listed_zero_price_in_batch_falls_back_to_nav(self):
        def stock_all(assets):
            return [_quote("159612", 1.98), _quote("163806", 0.0)]  # 163806 无效价

        def fund_all(assets):
            return [_quote(a.code, 1.24, "daily_nav") for a in assets]

        svc, _, _ = _make_service(stock_all=stock_all, fund_all=fund_all)
        quotes = await svc.fetch_all([_asset("159612"), _asset("163806")])
        by = {q.code: q for q in quotes}
        assert by["163806"].price == 1.24
        assert by["163806"].data_kind is DataKind.DAILY_NAV
        assert by["159612"].price == 1.98


class TestLegacyCacheCompat:
    async def test_cached_daily_nav_entry_maps_to_data_kind(self):
        # Review Focus #3：旧缓存 extra['data_type']='daily_nav' 条目读回正常
        svc, _, _ = _make_service()
        legacy = _quote("003376", 1.37).model_dump()
        legacy.pop("data_kind", None)
        legacy["extra"] = {"data_type": "daily_nav"}
        svc._cache.async_get = AsyncMock(return_value=legacy)
        q = await svc.fetch_single(_asset("003376"))
        assert q.data_kind is DataKind.DAILY_NAV


class TestSchemaFailureCounter:
    async def test_schema_failure_counter_alerts_after_three(self):
        # Review Focus #5：同源连续 schema 失败 ≥3 → error 级告警
        svc, _, _ = _make_service(
            stock_single=lambda a: _quote(a.code, 0.0),
            fund_single=lambda a: _quote(a.code, 1.24, "daily_nav"),
        )
        with patch("fcli.services.quote_service.logger") as log_mock:
            for _ in range(3):
                await svc.fetch_single(_asset("163806"))
            assert log_mock.error.called
        assert svc._schema_failures.get("eastmoney", 0) >= 3


class TestQuoteToDict:
    def test_includes_data_kind_and_extra(self):
        svc, _, _ = _make_service()
        d = svc._quote_to_dict(_quote("003376", 1.37, "daily_nav"))
        assert d["data_kind"] == "daily_nav"
        assert d["extra"] == {"data_type": "daily_nav"}

    def test_extra_defaults_empty_dict(self):
        svc, _, _ = _make_service()
        d = svc._quote_to_dict(_quote("159612", 1.98))
        assert d["extra"] == {}
        assert d["data_kind"] == "realtime"


class TestSaveQuoteTtl:
    async def test_daily_nav_uses_long_ttl(self):
        svc, _, _ = _make_service()  # cache_strategy.get_ttl 返回 60
        await svc._save_quote(_quote("003376", 1.37, "daily_nav"), "fund_nav")
        ttl = svc._cache.async_set.call_args.args[2]
        assert ttl >= 3600

    async def test_realtime_uses_strategy_ttl(self):
        svc, _, _ = _make_service()
        await svc._save_quote(_quote("159612", 1.98), "eastmoney")
        ttl = svc._cache.async_set.call_args.args[2]
        assert ttl == 60


class TestChainExhaustedVisibility:
    async def test_exhausted_assets_logged(self):
        """[Important] 全链失败的资产必须 warning 汇总（R12）。"""
        svc, _, _ = _make_service()  # 两源都返回 None
        with patch("fcli.services.quote_service.logger") as log_mock:
            q = await svc.fetch_single(_asset("999999"))
            assert q is None
            warnings = [str(c) for c in log_mock.warning.call_args_list]
            assert any("exhausted" in w for w in warnings), warnings


class TestGroupPartialPreservation:
    async def test_mid_group_exception_keeps_earlier_results(self):
        """[Important] 组内中途异常不得丢弃已取结果（fallback_enabled=False）。"""
        svc, _, _ = _make_service(
            stock_all=lambda assets: [_quote("159612", 1.98)],
            fund_all=lambda assets: (_ for _ in ()).throw(RuntimeError("net down")),
        )
        svc._config.datasource.fallback_enabled = False
        with patch("fcli.services.quote_service.logger") as log_mock:
            quotes = await svc.fetch_all([_asset("159612"), _asset("163806")])
        assert {q.code for q in quotes} == {"159612"}  # 源1 结果保留
        assert log_mock.error.called  # R12：异常显性化


class TestStructuredLogging:
    async def test_quote_fetched_log_renders_context(self, caplog, monkeypatch):
        """[hotfix] LogContext 必须走 context= 关键字；位置参数触发 % 格式化 TypeError。"""
        import logging as std_logging

        from fcli.utils.logger import quote_logger as real_logger

        monkeypatch.setattr("fcli.services.quote_service.logger", real_logger)
        with caplog.at_level(std_logging.INFO, logger="fcli.quote"):
            svc, _, _ = _make_service()
            await svc._save_quote(_quote("003376", 1.37, "daily_nav"), "fund_nav")

        msg = caplog.records[-1].getMessage()
        assert msg.startswith("Quote fetched")  # 修复前：TypeError
        assert "code=003376" in msg  # 统一日志后：kv 渲染进 message


class TestSourceAttribution:
    async def test_save_quote_records_source_in_extra(self):
        """数据源随 Quote 落缓存（展示层"来源"列依据）。"""
        svc, _, _ = _make_service()
        q = await svc._save_quote(_quote("007605", 1.61, data_kind=DataKind.ESTIMATE), "etf88")
        assert q.extra["source"] == "etf88"
        cached = svc._cache.async_set.call_args.args[1]
        assert cached["extra"]["source"] == "etf88"
