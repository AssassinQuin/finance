"""Unit tests for data commands (refresh-master market option parsing)."""

import pytest
import typer

from fcli.commands.data import _parse_markets
from fcli.core.models import Market


class TestParseMarkets:
    def test_empty_returns_none(self):
        """无 -m 时返回 None（表示刷新全部市场）。"""
        assert _parse_markets([]) is None

    def test_lowercase(self):
        """小写 cn 应解析为 Market.CN（原 bug：直接 Market('cn') 崩溃）。"""
        assert _parse_markets(["cn"]) == [Market.CN]

    def test_case_insensitive(self):
        assert _parse_markets(["CN", "hk", "Us"]) == [Market.CN, Market.HK, Market.US]

    def test_strips_whitespace(self):
        assert _parse_markets([" cn "]) == [Market.CN]

    def test_invalid_raises_bad_parameter(self):
        """非法市场值应抛 typer.BadParameter（清晰错误），而非裸 ValueError。"""
        with pytest.raises(typer.BadParameter):
            _parse_markets(["jp"])
