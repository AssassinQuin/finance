"""Unit tests for GoldReserveStore."""

from datetime import date

import pytest

from fcli.core.models import GoldReserve
from fcli.core.stores.gold import GoldReserveStore


@pytest.mark.asyncio
class TestGoldReserveStore:
    """Tests for GoldReserveStore with V2 schema."""

    async def test_save_gold_reserve(self, db_setup, sample_gold_data):
        """Test saving gold reserve data."""
        store = GoldReserveStore()
        result = await store.save(sample_gold_data)
        assert result is True

    async def test_get_latest_gold_reserve(self, db_setup):
        """Test retrieving latest gold reserve."""
        store = GoldReserveStore()
        latest = await store.get_latest("USA")
        assert latest is not None
        assert latest.country_code == "USA"
        assert latest.amount_tonnes > 0

    async def test_get_latest_date(self, db_setup):
        """Test getting latest data date."""
        store = GoldReserveStore()
        latest_date = await store.get_latest_date()
        assert latest_date is not None
        assert isinstance(latest_date, date)

    async def test_get_latest_with_stats(self, db_setup):
        """Test stats query returns trend + change fields."""
        store = GoldReserveStore()
        results = await store.get_latest_with_stats()
        assert isinstance(results, list)
        assert len(results) > 0

        result = results[0]
        assert "country_code" in result
        assert "country_name" in result
        assert "gold_tonnes" in result
        assert "yoy_change" in result
        assert "ytd_change" in result
        assert "monthly_trend" in result

    async def test_get_country_history(self, db_setup):
        """Test retrieving country history."""
        store = GoldReserveStore()
        history = await store.get_country_history("USA", days=30)
        assert isinstance(history, list)
        if len(history) > 0:
            assert all(isinstance(h, GoldReserve) for h in history)
