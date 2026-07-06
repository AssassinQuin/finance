"""Unit tests for GoldReserveService.get_changes_summary."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from fcli.core.models.gold import ChangeValue, CountryChange
from fcli.services.gold_reserve_service import GoldReserveService


def _make_service(store_mock):
    """构造 service 并注入 mock store。"""
    return GoldReserveService(
        gold_reserve_store=store_mock,
        imf_scraper=MagicMock(),
        cache=MagicMock(),
        cache_strategy=MagicMock(),
    )


@pytest.mark.asyncio
class TestGetChangesSummary:
    async def test_empty_store_returns_empty_list(self):
        store = AsyncMock()
        store.get_top_countries_history.return_value = {}
        svc = _make_service(store)
        result = await svc.get_changes_summary()
        assert result == []

    async def test_full_data_computes_all_horizons(self):
        store = AsyncMock()
        points_china = [
            {"date": "2024-01", "amount": 88.0, "country_name": "China"},
            {"date": "2024-07", "amount": 94.0, "country_name": "China"},
            {"date": "2024-10", "amount": 97.0, "country_name": "China"},
            {"date": "2024-12", "amount": 99.0, "country_name": "China"},
            {"date": "2025-01", "amount": 100.0, "country_name": "China"},
        ]
        points_usa = [
            {"date": "2024-01", "amount": 200.0, "country_name": "United States"},
            {"date": "2024-07", "amount": 195.0, "country_name": "United States"},
            {"date": "2024-10", "amount": 190.0, "country_name": "United States"},
            {"date": "2024-12", "amount": 180.0, "country_name": "United States"},
            {"date": "2025-01", "amount": 170.0, "country_name": "United States"},
        ]
        store.get_top_countries_history.return_value = {
            "CHN": points_china,
            "USA": points_usa,
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()

        assert len(result) == 2
        assert result[0].country_code == "CHN"  # 12m=+12 在前
        assert result[1].country_code == "USA"  # 12m=-30 在后
        chn = result[0]
        assert chn.change_1m is not None and chn.change_1m.absolute == pytest.approx(1.0)
        assert chn.change_3m is not None and chn.change_3m.absolute == pytest.approx(3.0)
        assert chn.change_6m is not None and chn.change_6m.absolute == pytest.approx(6.0)
        assert chn.change_12m is not None and chn.change_12m.absolute == pytest.approx(12.0)
        assert chn.change_12m.percent == pytest.approx(12.0 / 88.0)

    async def test_short_history_marks_missing_horizons_none(self):
        store = AsyncMock()
        short_points = [
            {"date": "2024-09", "amount": 50.0, "country_name": "NewCountry"},
            {"date": "2024-10", "amount": 50.5, "country_name": "NewCountry"},
            {"date": "2024-11", "amount": 51.0, "country_name": "NewCountry"},
            {"date": "2024-12", "amount": 51.5, "country_name": "NewCountry"},
            {"date": "2025-01", "amount": 52.0, "country_name": "NewCountry"},
        ]
        store.get_top_countries_history.return_value = {"NEW": short_points}
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert len(result) == 1
        cc = result[0]
        assert cc.change_1m is not None
        assert cc.change_3m is not None
        assert cc.change_6m is None
        assert cc.change_12m is None

    async def test_zero_prev_amount_marks_none(self):
        store = AsyncMock()
        points = [
            {"date": "2024-12", "amount": 0.0, "country_name": "Zero"},
            {"date": "2025-01", "amount": 10.0, "country_name": "Zero"},
        ]
        store.get_top_countries_history.return_value = {"ZERO": points}
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].change_1m is None

    async def test_sort_tiebreak_by_country_code(self):
        store = AsyncMock()
        base_points = [
            {"date": "2024-01", "amount": 100.0, "country_name": "X"},
            {"date": "2025-01", "amount": 110.0, "country_name": "X"},
        ]
        store.get_top_countries_history.return_value = {
            "ZZZ": [dict(p, country_name="Zzz") for p in base_points],
            "AAA": [dict(p, country_name="Aaa") for p in base_points],
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].country_code == "AAA"
        assert result[1].country_code == "ZZZ"

    async def test_missing_12m_sorts_last(self):
        store = AsyncMock()
        store.get_top_countries_history.return_value = {
            "FULL": [
                {"date": "2024-01", "amount": 100.0, "country_name": "Full"},
                {"date": "2025-01", "amount": 110.0, "country_name": "Full"},
            ],
            "SHORT": [
                {"date": "2025-01", "amount": 9999.0, "country_name": "Short"},
            ],
        }
        svc = _make_service(store)

        result = await svc.get_changes_summary()
        assert result[0].country_code == "FULL"
        assert result[1].country_code == "SHORT"
