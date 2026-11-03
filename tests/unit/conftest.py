"""Unit test fixtures for command tests."""

from datetime import datetime

from fcli.models import (
    Asset,
    AssetType,
    Market,
    Quote,
)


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
