"""Unit tests for market commands."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.commands.market import _get_fund_detail, _update_fund_data
from tests.unit.conftest import make_sample_fund


def _make_session_mock():
    session_mock = MagicMock()
    session_mock.return_value.__aenter__ = AsyncMock(return_value=None)
    session_mock.return_value.__aexit__ = AsyncMock(return_value=False)
    return session_mock


@pytest.fixture
def mock_container():
    with patch("fcli.commands.market.container") as mock:
        mock.session = _make_session_mock()
        mock.fund_service = AsyncMock()
        yield mock


@pytest.fixture
def mock_presenter():
    with patch("fcli.commands.market.ConsolePresenter") as mock:
        yield mock


class TestGetFundDetail:
    async def test_detail_found(self, mock_container, mock_presenter):
        fund = make_sample_fund()
        mock_container.fund_service.get_by_code.return_value = fund

        result = await _get_fund_detail("510300")

        assert result == fund
        mock_container.fund_service.get_by_code.assert_called_once_with("510300")

    async def test_detail_not_found(self, mock_container, mock_presenter):
        mock_container.fund_service.get_by_code.return_value = None

        result = await _get_fund_detail("000000")

        assert result is None
        mock_container.fund_service.get_by_code.assert_called_once_with("000000")


class TestUpdateFundData:
    async def test_update_success(self, mock_container, mock_presenter):
        mock_container.fund_service.update_fund_data.return_value = 50

        result = await _update_fund_data(None, force=False)

        assert result == 50
        mock_container.fund_service.update_fund_data.assert_called_once_with(None, force=False)

    async def test_update_with_type(self, mock_container, mock_presenter):
        mock_container.fund_service.update_fund_data.return_value = 20

        result = await _update_fund_data("ETF", force=True)

        assert result == 20
        mock_container.fund_service.update_fund_data.assert_called_once_with("ETF", force=True)

    async def test_update_no_changes(self, mock_container, mock_presenter):
        mock_container.fund_service.update_fund_data.return_value = 0

        result = await _update_fund_data(None, force=False)

        assert result == 0


class TestUpdatePremiumHistory:
    async def test_updates_default_etf_codes(self, mock_container):
        from datetime import date

        from fcli.commands.market import _update_premium_history

        records = [make_sample_fund()]
        mock_container.etf_premium_service.update_history = AsyncMock(return_value=records)

        result = await _update_premium_history(None, date(2026, 1, 1))

        assert result == records
        mock_container.etf_premium_service.update_history.assert_called_once_with(None, start_date=date(2026, 1, 1))
