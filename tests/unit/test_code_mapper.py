"""Unit tests for code_mapper."""

import pytest

from fcli.codemap import code_mapper
from fcli.models import AssetType, Market


class TestInferMarket:
    @pytest.mark.parametrize("code,expected", [("600519", Market.CN), ("000001", Market.CN), ("159001", Market.CN)])
    def test_infer_market(self, code, expected):
        assert code_mapper.infer_market(code) == expected


class TestInferType:
    @pytest.mark.parametrize(
        "code,expected", [("GC", AssetType.GOLD), ("XAU", AssetType.GOLD), ("GOLD", AssetType.GOLD)]
    )
    def test_infer_type(self, code, expected):
        assert code_mapper.infer_type(code) == expected


class TestIsFundAmbiguous:
    @pytest.mark.parametrize("code,expected", [("000001", True), ("000218", True), ("007605", True)])
    def test_is_fund_ambiguous(self, code, expected):
        assert code_mapper.is_fund_ambiguous(code) is expected


class TestIsLikelyListed:
    """is_likely_listed: 代码是否像场内交易品种(ETF/LOF)，决定优先试股票行情接口。

    宽松匹配场内段；部分场外基金(如 163806 债基)代码可能落入场内段，
    由 quote_service 股票接口无数据时兜底净值源纠正，本方法不负责保证绝对正确。
    """

    @pytest.mark.parametrize("code", ["159612", "159001", "150000"])
    def test_listed_prefix_returns_true(self, code):
        assert code_mapper.is_likely_listed(code) is True

    @pytest.mark.parametrize("code", ["003376", "007605", "009656"])
    def test_otc_prefix_returns_false(self, code):
        assert code_mapper.is_likely_listed(code) is False

    def test_listed_prefix_but_actually_otc_returns_true(self):
        assert code_mapper.is_likely_listed("163806") is True

    @pytest.mark.parametrize("code", ["600519", "000001", "00700"])
    def test_non_listed_fund_returns_false(self, code):
        assert code_mapper.is_likely_listed(code) is False


class TestToSinaCode:
    @pytest.mark.parametrize(
        "code,market,expected",
        [("600519", Market.CN, "sh600519"), ("000001", Market.CN, "sz000001"), ("SH600519", Market.CN, "sh600519")],
    )
    def test_to_sina_code(self, code, market, expected):
        assert code_mapper.to_sina_code(code, market) == expected


class TestToEastmoneySecid:
    @pytest.mark.parametrize(
        "api_code,market,expected",
        [("sh600519", Market.CN, "1.600519"), ("sz000001", Market.CN, "0.000001"), ("600519", Market.CN, "1.600519")],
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
