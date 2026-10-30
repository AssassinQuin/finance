"""QuotePresenter 状态列测试 — 区分实时价与日净值。"""

from datetime import datetime
from io import StringIO

from rich.console import Console

from fcli.core.models import AssetType, Market, Quote
from fcli.utils import quote_presenter
from fcli.utils.quote_presenter import QuotePresenter


def _quote(code: str, price: float, data_type: str | None = None) -> Quote:
    return Quote(
        code=code,
        name=code,
        price=price,
        change_percent=1.0,
        update_time=datetime(2026, 7, 21),
        market=Market.CN,
        type=AssetType.FUND,
        extra={"data_type": data_type} if data_type else {},
    )


def _capture(quotes: list[Quote]) -> str:
    buf = StringIO()
    test_console = Console(file=buf, force_terminal=False, width=200)
    orig = quote_presenter.console
    quote_presenter.console = test_console
    try:
        QuotePresenter.print_quote_table(quotes)
    finally:
        quote_presenter.console = orig
    return buf.getvalue()


class TestGetStatusDisplay:
    def test_daily_nav_shows_jingzhi(self):
        text, _ = QuotePresenter._get_status_display("daily_nav")
        assert text == "净值"

    def test_realtime_and_none_default_shows_shishi(self):
        assert QuotePresenter._get_status_display(None)[0] == "实时"
        assert QuotePresenter._get_status_display("realtime")[0] == "实时"


class TestStatusColumn:
    def test_status_header_present(self):
        out = _capture([_quote("159612", 19.8)])
        assert "状态" in out

    def test_nav_quote_marked_jingzhi(self):
        out = _capture([_quote("003376", 1.37, "daily_nav")])
        assert "净值" in out
        assert "实时" not in out

    def test_realtime_quote_marked_shishi(self):
        out = _capture([_quote("159612", 19.8)])  # 无 data_type → 实时
        assert "实时" in out
        assert "净值" not in out
