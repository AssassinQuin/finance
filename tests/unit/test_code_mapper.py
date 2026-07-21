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


class TestIsLikelyListed:
    """is_likely_listed: 代码是否像场内交易品种(ETF/LOF)，决定优先试股票行情接口。

    宽松匹配场内段；部分场外基金(如 163806 债基)代码可能落入场内段，
    由 quote_service 股票接口无数据时兜底净值源纠正，本方法不负责保证绝对正确。
    """

    @pytest.mark.parametrize(
        "code",
        ["159612", "159001", "150000", "161725", "160000", "510300", "500001", "520000"],
    )
    def test_listed_prefix_returns_true(self, code):
        # 场内段: 159/15x(深ETF/LOF) 16x(深LOF) 50x/51x/52x(沪ETF/LOF)
        assert code_mapper.is_likely_listed(code) is True

    @pytest.mark.parametrize(
        "code",
        ["003376", "007605", "009656", "012708", "000218", "110011", "110001"],
    )
    def test_otc_prefix_returns_false(self, code):
        # 场外开放式基金段(00x/01x/11x)直接走净值源，省去股票接口失败请求
        assert code_mapper.is_likely_listed(code) is False

    def test_listed_prefix_but_actually_otc_returns_true(self):
        # 163806(中银增利债,实际场外)代码 16x 落入场内段 —— 本方法返回 True，
        # 由 quote_service 股票接口无数据时兜底净值源纠正
        assert code_mapper.is_likely_listed("163806") is True

    @pytest.mark.parametrize(
        "code",
        ["600519", "000001", "00700", "AAPL"],
    )
    def test_non_listed_fund_returns_false(self, code):
        assert code_mapper.is_likely_listed(code) is False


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
