"""Unit tests for new gold change models."""

import pytest
from pydantic import ValidationError

from fcli.core.models.gold import ChangeValue, CountryChange


class TestChangeValue:
    def test_positive_change(self):
        cv = ChangeValue(absolute=12.3, percent=0.005)
        assert cv.absolute == 12.3
        assert cv.percent == 0.005

    def test_negative_change(self):
        cv = ChangeValue(absolute=-5.0, percent=-0.002)
        assert cv.absolute == -5.0
        assert cv.percent == -0.002

    def test_zero_change(self):
        cv = ChangeValue(absolute=0.0, percent=0.0)
        assert cv.absolute == 0.0

    def test_missing_field_raises(self):
        with pytest.raises(ValidationError):
            ChangeValue(absolute=1.0)  # type: ignore[call-arg]


class TestCountryChange:
    def test_full_changes(self):
        cc = CountryChange(
            country_code="USA",
            country_name="United States",
            current_amount=8133.5,
            current_date="2025-06",
            change_1m=ChangeValue(absolute=0.0, percent=0.0),
            change_3m=ChangeValue(absolute=1.2, percent=0.0001),
            change_6m=ChangeValue(absolute=-2.3, percent=-0.0003),
            change_12m=ChangeValue(absolute=5.0, percent=0.0006),
        )
        assert cc.country_code == "USA"
        assert cc.change_12m is not None
        assert cc.change_12m.absolute == 5.0

    def test_missing_changes_default_none(self):
        cc = CountryChange(
            country_code="ABC",
            country_name="Country ABC",
            current_amount=100.0,
            current_date="2025-06",
        )
        assert cc.change_1m is None
        assert cc.change_3m is None
        assert cc.change_6m is None
        assert cc.change_12m is None

    def test_partial_changes(self):
        cc = CountryChange(
            country_code="XYZ",
            country_name="Country XYZ",
            current_amount=50.0,
            current_date="2025-06",
            change_1m=ChangeValue(absolute=1.0, percent=0.02),
        )
        assert cc.change_1m is not None
        assert cc.change_12m is None

