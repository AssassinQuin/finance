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
