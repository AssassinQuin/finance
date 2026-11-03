"""QuotePresenter 状态列测试 — 区分实时价/盘中估值/日净值（data_kind）。"""

from datetime import datetime
from io import StringIO

from rich.console import Console

from fcli import render as quote_presenter
from fcli.models import AssetType, DataKind, Market, Quote
from fcli.render import QuotePresenter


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

    def test_cumulative_column(self):
        out = _capture([self._q()], cumret={"007605": 2.3})
        assert "+2.30%" in out

    def test_premium_column_for_listed_etf(self):
        q = self._q("159612", 20.5, kind=DataKind.REALTIME, source=None)
        q = q.model_copy(update={"extra": {"source": "sina"}})
        out = _capture([q], premium={"159612": 0.85})
        assert "+0.85%" in out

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
        assert "+1.00%" in out
        assert "涨1" in out and "跌1" in out
