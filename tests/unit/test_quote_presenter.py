"""QuotePresenter 状态列测试 — 区分实时价/盘中估值/日净值（data_kind）。"""

from datetime import datetime
from io import StringIO

from rich.console import Console

from fcli.core.models import AssetType, DataKind, Market, Quote
from fcli.utils import quote_presenter
from fcli.utils.quote_presenter import QuotePresenter


def _quote(code: str, price: float, data_kind: DataKind = DataKind.REALTIME) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        change_percent=1.0,
        update_time=datetime(2026, 7, 21),
        market=Market.CN,
        type=AssetType.FUND,
        data_kind=data_kind,
    )


def _capture(quotes: list[Quote], **kw) -> str:
    buf = StringIO()
    test_console = Console(file=buf, force_terminal=False, width=200)
    orig = quote_presenter.console
    quote_presenter.console = test_console
    try:
        QuotePresenter.print_quote_table(quotes, **kw)
    finally:
        quote_presenter.console = orig
    return buf.getvalue()


class TestGetStatusDisplay:
    def test_daily_nav_shows_jingzhi(self):
        text, _ = QuotePresenter._get_status_display(DataKind.DAILY_NAV)
        assert text == "净值"

    def test_estimate_shows_guzhi(self):
        """估算值标注「估值」，不得冒充实时或净值。"""
        text, _ = QuotePresenter._get_status_display(DataKind.ESTIMATE)
        assert text == "估值"

    def test_realtime_shows_shishi(self):
        assert QuotePresenter._get_status_display(DataKind.REALTIME)[0] == "实时"


class TestStatusColumn:
    def test_status_header_present(self):
        out = _capture([_quote("159612", 19.8)])
        assert "状态" in out

    def test_nav_quote_marked_jingzhi(self):
        out = _capture([_quote("003376", 1.37, DataKind.DAILY_NAV)])
        assert "净值" in out
        assert "实时" not in out
        assert "估值" not in out

    def test_realtime_quote_marked_shishi(self):
        out = _capture([_quote("159612", 19.8)])
        assert "实时" in out
        assert "净值" not in out

    def test_estimate_quote_marked_guzhi(self):
        """Review Focus（spec §3.5）：估算值可见标注。"""
        out = _capture([_quote("007605", 1.627, DataKind.ESTIMATE)])
        assert "估值" in out
        assert "实时" not in out
        assert "净值" not in out


class TestEnhancedColumns:
    def _q(self, code="007605", price=1.61, kind=DataKind.ESTIMATE, **extra_kw):
        kw = {
            "code": code,
            "name": code,
            "price": price,
            "change_percent": -0.7,
            "update_time": datetime.now(),
            "market": Market.CN,
            "type": AssetType.FUND,
            "data_kind": kind,
            "extra": {"source": "etf88"},
        }
        kw["extra"].update(extra_kw)
        return Quote(**kw)

    def test_source_kept_in_extra_not_column(self):
        """来源不再占列（信息在 extra/日志），表头无来源列。"""
        out = _capture([self._q()])
        assert "来源" not in out
        assert self._q().extra["source"] == "etf88"

    def test_cumulative_column(self):
        out = _capture([self._q()], cumret={"007605": 2.3})
        assert "+2.30%" in out

    def test_premium_column_for_listed_etf(self):
        q = self._q("159612", 20.5, kind=DataKind.REALTIME, source=None)
        q = q.model_copy(update={"extra": {"source": "sina"}})
        out = _capture([q], premium={"159612": 0.85})
        assert "+0.85%" in out

    def test_deviation_shown_for_estimate(self):
        out = _capture([self._q(deviation="0.42")])
        assert "0.42" in out

    def test_day_range_for_listed(self):
        q = Quote(
            code="510300",
            name="沪深300ETF",
            price=40.79,
            change_percent=-0.78,
            update_time=datetime.now(),
            market=Market.CN,
            type=AssetType.FUND,
            high=41.1,
            low=40.2,
        )
        out = _capture([q])
        assert "2.2%" in out  # (41.1-40.2)/40.2 振幅

    def test_summary_row(self):
        quotes = [
            self._q("a", 1.0, kind=DataKind.REALTIME).model_copy(
                update={"change_percent": 5.0, "code": "a", "extra": {"source": "x"}}
            ),
            self._q("b", 1.0, kind=DataKind.REALTIME).model_copy(
                update={"change_percent": -3.0, "code": "b", "extra": {"source": "x"}}
            ),
        ]
        out = _capture(quotes)
        assert "+1.00%" in out  # 平均
        assert "涨1" in out and "跌1" in out

    def test_stale_estimate_flagged(self):
        from datetime import timedelta

        q = Quote(
            code="007605",
            name="x",
            price=1.6,
            change_percent=0.0,
            update_time=datetime.now() - timedelta(minutes=30),
            market=Market.CN,
            type=AssetType.FUND,
            data_kind=DataKind.ESTIMATE,
            extra={"source": "etf88"},
        )
        out = _capture([q])
        assert "⚠" in out
