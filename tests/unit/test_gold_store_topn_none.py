"""Unit tests for get_top_countries_history top_n=None branch."""

from unittest.mock import AsyncMock, patch

import pytest

from fcli.core.stores.gold import GoldReserveStore


@pytest.mark.asyncio
class TestGetTopCountriesHistoryTopNNone:
    """top_n=None 应返回全部国家，top_n=int 沿用切片行为。"""

    async def test_top_n_none_returns_all_countries(self):
        store = GoldReserveStore()
        latest_rows = [
            {"country_code": "USA", "country_name": "United States", "gold_tonnes": 8133.5},
            {"country_code": "CHN", "country_name": "China", "gold_tonnes": 2264.3},
            {"country_code": "DEU", "country_name": "Germany", "gold_tonnes": 3352.0},
        ]
        history_rows: list[dict] = []

        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = True
            mock_db.fetch_all = AsyncMock(side_effect=[latest_rows, history_rows])
            result = await store.get_top_countries_history(top_n=None, months=13)

        assert set(result.keys()) == {"USA", "CHN", "DEU"}

    async def test_top_n_int_slices_top_n(self):
        store = GoldReserveStore()
        latest_rows = [
            {"country_code": "USA", "country_name": "United States", "gold_tonnes": 8133.5},
            {"country_code": "CHN", "country_name": "China", "gold_tonnes": 2264.3},
            {"country_code": "DEU", "country_name": "Germany", "gold_tonnes": 3352.0},
        ]
        history_rows: list[dict] = []

        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = True
            mock_db.fetch_all = AsyncMock(side_effect=[latest_rows, history_rows])
            result = await store.get_top_countries_history(top_n=2, months=13)

        assert set(result.keys()) == {"USA", "DEU"}

    async def test_db_disabled_returns_empty(self):
        store = GoldReserveStore()
        with patch("fcli.core.stores.gold.Database") as mock_db:
            mock_db.is_enabled.return_value = False
            result = await store.get_top_countries_history(top_n=None, months=13)
        assert result == {}
