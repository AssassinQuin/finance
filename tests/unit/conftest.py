"""Unit test fixtures for command tests."""

from datetime import datetime
from unittest.mock import patch

import pytest

from fcli.core.models import (
    Asset,
    AssetType,
    Market,
    Quote,
)


@pytest.fixture
def mock_presenter():
    """Mock ConsolePresenter for all command tests."""
    with (
        patch("fcli.commands.watchlist.ConsolePresenter") as wl_p,
        patch("fcli.commands.market.ConsolePresenter") as mk_p,
    ):
        yield {
            "watchlist": wl_p,
            "market": mk_p,
        }


def make_sample_asset(code: str = "600519", name: str = "贵州茅台") -> Asset:
    return Asset(
        code=code,
        api_code=f"sh{code}",
        name=name,
        market=Market.CN,
        type=AssetType.STOCK,
    )


def make_sample_quote(code: str = "600519", name: str = "贵州茅台") -> Quote:
    return Quote(
        code=code,
        name=name,
        price=1800.0,
        change_percent=1.5,
        update_time=datetime.now(),
        market=Market.CN,
        type=AssetType.STOCK,
    )


def make_sample_fund(code: str = "510300", name: str = "沪深300ETF") -> Asset:
    """v6: AssetMaster 已删，测试统一用 Asset。"""
    return Asset(
        code=code,
        api_code=code,
        name=name,
        market=Market.CN,
        type=AssetType.FUND,
    )
