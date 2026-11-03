"""Unit tests for watchlist commands."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.cli import _add, _query, _rm
from tests.unit.conftest import make_sample_asset, make_sample_quote


@pytest.fixture
def mock_container():
    """v6：container 已删，patch commands 模块内的域单例名。"""
    mock = MagicMock()
    mock.watchlist_service = AsyncMock()
    mock.quote_service = AsyncMock()
    mock.premium_service = AsyncMock()
    mock.history_service = AsyncMock()
    mock.file_cache = MagicMock()
    with patch.multiple(
        "fcli.cli",
        watchlist_service=mock.watchlist_service,
        quote_service=mock.quote_service,
        premium_service=mock.premium_service,
        history_service=mock.history_service,
        file_cache=mock.file_cache,
    ):
        yield mock


@pytest.fixture
def mock_presenter():
    with patch("fcli.cli.ConsolePresenter") as mock:
        yield mock


class TestQuery:
    async def test_query_with_assets(self, mock_container, mock_presenter):
        asset1 = make_sample_asset("600519")
        asset2 = make_sample_asset("000858", "五粮液")
        quote1 = make_sample_quote("600519")
        quote2 = make_sample_quote("000858", "五粮液")
        mock_container.watchlist_service.list_assets.return_value = [asset1, asset2]
        mock_container.quote_service.fetch_all.return_value = [quote1, quote2]
        await _query()
        mock_container.watchlist_service.list_assets.assert_called_once()
        mock_container.quote_service.fetch_all.assert_called_once_with([asset1, asset2])
        mock_presenter.print_quote_table.assert_called_once_with([quote1, quote2], premium={}, cumret={})

    async def test_query_empty_watchlist(self, mock_container, mock_presenter):
        mock_container.watchlist_service.list_assets.return_value = []
        await _query()
        mock_container.watchlist_service.list_assets.assert_called_once()
        mock_presenter.print_warning.assert_called_once()
        assert "自选股列表为空" in mock_presenter.print_warning.call_args[0][0]
        mock_presenter.print_quote_table.assert_not_called()


class TestAdd:
    async def test_add_assets(self, mock_container, mock_presenter):
        mock_container.watchlist_service.add_assets.return_value = 3
        result = await _add(["600519", "000858", "AAPL"])
        assert result == 3
        mock_container.watchlist_service.add_assets.assert_called_once_with(["600519", "000858", "AAPL"])


class TestRm:
    async def test_remove_assets(self, mock_container, mock_presenter):
        mock_container.watchlist_service.remove_assets.return_value = 2
        result = await _rm(["600519", "000858"])
        assert result == 2
        mock_container.watchlist_service.remove_assets.assert_called_once_with(["600519", "000858"])


class TestAddBackfill:
    async def test_add_triggers_history_backfill_for_new_code(self, mock_container, mock_presenter):
        """v6：add 新代码后自动回填历史（失败不阻塞 add，R12 留痕）。"""
        from fcli.cli import _add_by_code

        mock_container.watchlist_service.add_assets.return_value = 1
        mock_container.history_service.backfill.return_value = {"513100": 730}
        mock_container.watchlist_service.list_assets.return_value = [make_sample_asset("513100", "纳指ETF")]

        await _add_by_code("513100")

        mock_container.history_service.backfill.assert_awaited_once()

    async def test_add_existing_code_skips_backfill(self, mock_container, mock_presenter):
        from fcli.cli import _add_by_code

        mock_container.watchlist_service.add_assets.return_value = 0  # 已存在

        await _add_by_code("513100")

        mock_container.history_service.backfill.assert_not_awaited()
