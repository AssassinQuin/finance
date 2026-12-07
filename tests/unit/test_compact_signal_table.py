"""默认信号表（fin）：按今日涨跌降序 + 涨跌红涨绿跌。"""

import re
from io import StringIO

from rich.console import Console

import fcli.cli as cli
from fcli import render
from tests.unit.conftest import make_sample_fund, make_sample_quote


def _asset(code):
    return make_sample_fund(code, f"债{code}")


def _quote(code, change):
    return make_sample_quote(code, f"债{code}").model_copy(update={"change_percent": change})


def _rows(assets, quotes):
    return cli._build_signal_rows(assets, quotes, {}, {}, {}, {}, None)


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
