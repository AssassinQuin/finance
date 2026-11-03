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


class TestAddBackfillIntegration:
    async def test_add_backfill_persists_rows_real_db(self, monkeypatch, tmp_path):
        """C1 回归：add 后回填必须真实落库（真 SQLite，stub 数据源，无网络）。"""
        from datetime import date as d

        from fcli import db
        from fcli.cli import _add_by_code
        from fcli.history import history_service
        from fcli.models import Asset
        from fcli.watchlist import watchlist_service as wl

        # OTC 基金代码 → backfill 走 nav 路径（stub 覆盖，无网络）
        asset = Asset(code="003376", api_code="003376", name="广发中债7-10年国开行A", market="CN", type="FUND")

        class _StubNav:
            async def fetch_nav_history(self, a, start_date=None):
                from fcli.sources.fund_nav import NavPoint

                return [
                    NavPoint(nav=1.9, date=d(2026, 10, 29)),
                    NavPoint(nav=1.8983, date=d(2026, 10, 30)),
                ]

        async def _add_ok(codes):
            return 1

        async def _list_one():
            return [asset]

        monkeypatch.setattr(wl, "add_assets", _add_ok)
        monkeypatch.setattr(wl, "list_assets", _list_one)
        monkeypatch.setattr(history_service, "_fund_nav_source", _StubNav())

        await _add_by_code("003376")

        # 回填落在默认库（FCLI_DATA_DIR，conftest 已指 tmp）

        async with db.session():
            n = await db.fetch_one("SELECT COUNT(*) AS n FROM asset_price_history WHERE code = '003376'")
        assert n["n"] >= 1, "回填数据未落库（C1 回归）"
