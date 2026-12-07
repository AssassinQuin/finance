"""默认信号表（fin）：按今日涨跌降序 + 涨跌红涨绿跌。"""

import fcli.cli as cli
from tests.unit.conftest import make_sample_fund, make_sample_quote


def _asset(code):
    return make_sample_fund(code, f"债{code}")


def _quote(code, change):
    return make_sample_quote(code, f"债{code}").model_copy(update={"change_percent": change})


def _rows(assets, quotes):
    return cli._build_signal_rows(assets, quotes, {}, {}, {}, {}, None)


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
