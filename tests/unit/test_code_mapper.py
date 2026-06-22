"""Unit tests for code_mapper."""

import pytest

from fcli.core.code_mapper import code_mapper
from fcli.core.models import AssetType, Market


class TestInferMarket:
    @pytest.mark.parametrize(
        "code,expected",
        [
            ("600519", Market.CN),
            ("000001", Market.CN),
            ("159001", Market.CN),
            ("SH600519", Market.CN),
            ("sz000001", Market.CN),
            ("00700", Market.HK),
            ("HK00700", Market.HK),
            ("AAPL", Market.US),
            ("aapl", Market.US),
            ("SP500", Market.US),
        ],
    )
    def test_infer_market(self, code, expected):
        assert code_mapper.infer_market(code) == expected


class TestInferType:
    @pytest.mark.parametrize(
        "code,expected",
        [
            # 黄金
            ("GC", AssetType.GOLD),
            ("XAU", AssetType.GOLD),
            ("GOLD", AssetType.GOLD),
            # 基金前缀
            ("159001", AssetType.FUND),
            ("110001", AssetType.FUND),
            ("150000", AssetType.FUND),
            ("160000", AssetType.FUND),
            ("500001", AssetType.FUND),
            ("510300", AssetType.FUND),
            ("520000", AssetType.FUND),
            # 股票（默认）
            ("600519", AssetType.STOCK),
            ("000001", AssetType.STOCK),  # 0 开头歧义，infer_type 默认 STOCK
            ("00700", AssetType.STOCK),   # HK 5 位
            ("AAPL", AssetType.STOCK),
        ],
    )
    def test_infer_type(self, code, expected):
        assert code_mapper.infer_type(code) == expected


class TestIsFundAmbiguous:
    @pytest.mark.parametrize(
        "code,expected",
        [
            ("000001", True),   # 0 开头 6 位
            ("000218", True),
            ("007605", True),
            ("012708", True),
            ("159001", False),  # 1 开头
            ("600519", False),  # 6 开头
            ("00700", False),   # 5 位（HK）
            ("AAPL", False),    # 字母
            ("0", False),       # 太短
        ],
    )
    def test_is_fund_ambiguous(self, code, expected):
        assert code_mapper.is_fund_ambiguous(code) is expected


class TestToSinaCode:
    @pytest.mark.parametrize(
        "code,market,expected",
        [
            ("600519", Market.CN, "sh600519"),
            ("000001", Market.CN, "sz000001"),
            ("SH600519", Market.CN, "sh600519"),
            ("sz000001", Market.CN, "sz000001"),
            ("00700", Market.HK, "rt_hk00700"),
            ("AAPL", Market.US, "gb_aapl"),
        ],
    )
    def test_to_sina_code(self, code, market, expected):
        assert code_mapper.to_sina_code(code, market) == expected


class TestToEastmoneySecid:
    @pytest.mark.parametrize(
        "api_code,market,expected",
        [
            ("sh600519", Market.CN, "1.600519"),
            ("sz000001", Market.CN, "0.000001"),
            ("600519", Market.CN, "1.600519"),
            ("00700", Market.HK, "116.00700"),
            ("AAPL", Market.US, "105.AAPL"),
        ],
    )
    def test_to_eastmoney_secid(self, api_code, market, expected):
        assert code_mapper.to_eastmoney_secid(api_code, market) == expected


class TestCreateAsset:
    def test_create_stock(self):
        asset = code_mapper.create_asset("600519")
        assert asset.code == "600519"
        assert asset.market is Market.CN
        assert asset.type is AssetType.STOCK
        assert asset.api_code == "sh600519"

    def test_create_fund_by_prefix(self):
        asset = code_mapper.create_asset("159001")
        assert asset.type is AssetType.FUND
        assert asset.api_code == "sz159001"

    def test_create_uppercases_code(self):
        asset = code_mapper.create_asset("aapl")
        assert asset.code == "AAPL"

    def test_create_strips_whitespace(self):
        asset = code_mapper.create_asset("  600519  ")
        assert asset.code == "600519"
