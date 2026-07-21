"""Unit tests for search command（统一资产搜索：股票/基金/指数）。"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import typer

from fcli.commands.search import _parse_asset_types, _search
from fcli.core.models import AssetMaster
from fcli.core.models.base import AssetType, Market


def _make_session_mock():
    session_mock = MagicMock()
    session_mock.return_value.__aenter__ = AsyncMock(return_value=None)
    session_mock.return_value.__aexit__ = AsyncMock(return_value=False)
    return session_mock


@pytest.fixture
def mock_container():
    with patch("fcli.commands.search.container") as mock:
        mock.session = _make_session_mock()
        mock.asset_search_service = AsyncMock()
        yield mock


@pytest.fixture
def mock_presenter():
    with patch("fcli.commands.search.ConsolePresenter") as mock:
        yield mock


def _make_asset(code="600519", name="贵州茅台", atype=AssetType.STOCK, market=Market.CN) -> AssetMaster:
    return AssetMaster(code=code, name=name, asset_type=atype, market=market, source="test")


class TestParseAssetTypes:
    def test_none_returns_none(self):
        assert _parse_asset_types(None) is None

    def test_single(self):
        assert _parse_asset_types(["STOCK"]) == [AssetType.STOCK]

    def test_case_insensitive_multi(self):
        assert _parse_asset_types(["stock", "fund", "Index"]) == [
            AssetType.STOCK,
            AssetType.FUND,
            AssetType.INDEX,
        ]

    def test_invalid_raises_bad_parameter(self):
        """非法类型值应抛 typer.BadParameter（R12），而非裸 ValueError。"""
        with pytest.raises(typer.BadParameter):
            _parse_asset_types(["xxx"])


class TestSearch:
    async def test_search_with_results(self, mock_container, mock_presenter):
        assets = [
            _make_asset("600519", "贵州茅台"),
            _make_asset("510300", "沪深300ETF", AssetType.FUND),
        ]
        mock_container.asset_search_service.search.return_value = assets

        result = await _search("茅台", None, 30)

        assert result == assets
        mock_container.asset_search_service.search.assert_called_once_with("茅台", None, None, 30)

    async def test_search_with_type_filter(self, mock_container, mock_presenter):
        assets = [_make_asset("600519", "贵州茅台", AssetType.STOCK)]
        mock_container.asset_search_service.search.return_value = assets

        result = await _search("茅台", [AssetType.STOCK], 10)

        assert result == assets
        mock_container.asset_search_service.search.assert_called_once_with("茅台", [AssetType.STOCK], None, 10)

    async def test_search_empty(self, mock_container, mock_presenter):
        mock_container.asset_search_service.search.return_value = []

        result = await _search("不存在的资产", None, 30)

        assert result == []
