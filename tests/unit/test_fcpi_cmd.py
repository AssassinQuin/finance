"""Unit tests for fcpi commands."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.commands.fcpi import _history, _index, _parse_overrides
from fcli.core.models.fcpi import compute_score


def _make_session_mock():
    session_mock = MagicMock()
    session_mock.return_value.__aenter__ = AsyncMock(return_value=None)
    session_mock.return_value.__aexit__ = AsyncMock(return_value=False)
    return session_mock


@pytest.fixture
def mock_container():
    with patch("fcli.commands.fcpi.container") as mock:
        mock.session = _make_session_mock()
        mock.fcpi_service = AsyncMock()
        yield mock


@pytest.fixture
def mock_presenter():
    with patch("fcli.commands.fcpi.ConsolePresenter") as mock:
        yield mock


class TestIndex:
    async def test_index_basic(self, mock_container, mock_presenter):
        analysis = {"total_score": 74.0, "level": "危机压力高", "status": "red"}
        mock_container.fcpi_service.get_fcpi_analysis.return_value = analysis

        await _index(overrides={}, save=False)

        mock_container.fcpi_service.get_fcpi_analysis.assert_called_once_with(overrides={})
        mock_presenter.print_fcpi_report.assert_called_once_with(analysis)
        mock_container.fcpi_service.save_snapshot.assert_not_called()

    async def test_index_with_override(self, mock_container, mock_presenter):
        analysis = {"total_score": 80.0, "level": "危机压力高", "status": "red"}
        mock_container.fcpi_service.get_fcpi_analysis.return_value = analysis

        await _index(overrides={"basis_trade": 900.0}, save=False)

        mock_container.fcpi_service.get_fcpi_analysis.assert_called_once_with(overrides={"basis_trade": 900.0})

    async def test_index_with_save(self, mock_container, mock_presenter):
        analysis = {"total_score": 60.0, "level": "警惕", "status": "yellow"}
        mock_container.fcpi_service.get_fcpi_analysis.return_value = analysis
        mock_container.fcpi_service.save_snapshot.return_value = True

        await _index(overrides={}, save=True)

        mock_container.fcpi_service.save_snapshot.assert_called_once_with(analysis)
        mock_presenter.print_success.assert_called_once()

    async def test_index_save_db_unavailable(self, mock_container, mock_presenter):
        analysis = {"total_score": 60.0, "level": "警惕", "status": "yellow"}
        mock_container.fcpi_service.get_fcpi_analysis.return_value = analysis
        mock_container.fcpi_service.save_snapshot.return_value = False

        await _index(overrides={}, save=True)

        mock_container.fcpi_service.save_snapshot.assert_called_once_with(analysis)
        mock_presenter.print_warning.assert_called_once()

    async def test_index_no_analysis(self, mock_container, mock_presenter):
        mock_container.fcpi_service.get_fcpi_analysis.return_value = {}

        await _index(overrides={}, save=False)

        mock_presenter.print_warning.assert_called_once()
        mock_presenter.print_fcpi_report.assert_not_called()


class TestHistory:
    async def test_history_with_data(self, mock_container, mock_presenter):
        data = [{"date": "2026-07-07", "value": 74.0, "level": "危机压力高"}]
        mock_container.fcpi_service.get_fcpi_history.return_value = data

        await _history(limit=30)

        mock_container.fcpi_service.get_fcpi_history.assert_called_once_with(limit=30)
        mock_presenter.print_fcpi_chart.assert_called_once_with(data)

    async def test_history_no_data(self, mock_container, mock_presenter):
        mock_container.fcpi_service.get_fcpi_history.return_value = []

        await _history(limit=30)

        mock_presenter.print_warning.assert_called_once()
        assert "暂无历史快照" in mock_presenter.print_warning.call_args[0][0]


class TestParseOverrides:
    """测试 --override 解析（纯函数）"""

    def test_parse_valid(self, mock_presenter):
        result = _parse_overrides(["basis_trade=900", "vix=20"])
        assert result == {"basis_trade": 900.0, "vix": 20.0}

    def test_parse_invalid_format(self, mock_presenter):
        result = _parse_overrides(["invalid"])
        assert result == {}

    def test_parse_invalid_value(self, mock_presenter):
        result = _parse_overrides(["basis_trade=abc"])
        assert result == {}

    def test_parse_none(self, mock_presenter):
        assert _parse_overrides(None) == {}


class TestComputeScore:
    """测试 compute_score 纯函数（防 direction 逻辑 bug）"""

    def test_high_below_green(self):
        spec = {"direction": "high", "green": 15.0, "yellow": 25.0}
        assert compute_score(10.0, spec) == 0.0

    def test_high_above_yellow(self):
        spec = {"direction": "high", "green": 15.0, "yellow": 25.0}
        assert compute_score(30.0, spec) == 1.0

    def test_high_mid_linear(self):
        spec = {"direction": "high", "green": 15.0, "yellow": 25.0}
        # 20 在 15-25 中点 → 0.5
        assert compute_score(20.0, spec) == 0.5

    def test_low_direction_more_negative_more_dangerous(self):
        spec = {"direction": "low", "green": -150.0, "yellow": -250.0}
        assert compute_score(-100.0, spec) == 0.0  # 高于 green，安全
        assert compute_score(-300.0, spec) == 1.0  # 低于 yellow，极危
        # 中美利差 -273 应是高危机（<-250）
        assert compute_score(-273.0, spec) == 1.0

    def test_band_in_range_safe(self):
        spec = {"direction": "band", "band_low": 1.5, "band_high": 2.0, "green": 0.0, "yellow": 0.5}
        assert compute_score(1.7, spec) == 0.0  # 区间内安全

    def test_band_out_of_range_dangerous(self):
        spec = {"direction": "band", "band_low": 1.5, "band_high": 2.0, "green": 0.0, "yellow": 0.5}
        assert compute_score(1.0, spec) > 0  # 偏离危险
        assert compute_score(2.5, spec) > 0

    def test_none_value_is_safe(self):
        spec = {"direction": "high", "green": 15.0, "yellow": 25.0}
        assert compute_score(None, spec) == 0.0  # 无数据不虚高


class TestSpreadDirection:
    """防中美利差方向 bug（中-美，负值=倒挂）—— 通过 service 集成测试"""

    async def test_cn_us_spread_is_negative_when_us_higher(self, mock_container, mock_presenter):
        """美10Y(4.5) > 中10Y(1.7) 时，中美利差应为负（倒挂）"""
        from unittest.mock import AsyncMock

        from fcli.services.fcpi_service import FCPIService

        # mock scraper：美 4.5%，中 1.7%；直接造 service 实例注入

        mock_scraper = AsyncMock()
        mock_scraper.fetch_auto_indicators.return_value = {
            "us_10y": {"value": 4.5, "date": "2026-07", "source_tag": "[live]"},
            "vix": {"value": None, "date": None, "source_tag": "[live]"},
            "hy_oas": {"value": None, "date": None, "source_tag": "[live]"},
            "term_premium": {"value": None, "date": None, "source_tag": "[live]"},
            "dxy": {"value": None, "date": None, "source_tag": "[live]"},
            "cn_10y": {"value": 1.7, "date": "2026-07", "source_tag": "[live]"},
        }
        # 用真实 service + mock scraper + 禁用 store
        from fcli.core.stores.fcpi import FCPIHistoryStore

        store = FCPIHistoryStore()
        service = FCPIService(fcpi_history_store=store, fcpi_scraper=mock_scraper)

        analysis = await service.get_fcpi_analysis()
        spread_indicator = next(i for i in analysis["indicators"] if i["key"] == "cn_us_spread")
        # 中-美 = 1.7-4.5 = -2.8% = -280 BP（负值，倒挂）
        assert spread_indicator["value"] < 0, f"中美利差应为负（倒挂），实际 {spread_indicator['value']}"
        assert spread_indicator["status"] == "red", "深度倒挂(>-250BP)应红"


class TestVulnerabilitySingleRed:
    """脆弱性判断：维度内单指标🔴应触发告警，即便被维度均分稀释（防漏报）。

    场景：震源维度仅 us_10y 一个🔴(4.5%→0.98)，其余指标 None→0，
    维度均分 0.245<0.67。旧逻辑 shock_red=False → 平静信号（漏报）；
    期望：单指标🔴即应让该维度计入脆弱性判断。
    """

    async def test_single_red_triggers_warning_despite_low_dim_avg(self):
        from unittest.mock import AsyncMock

        from fcli.services.fcpi_service import FCPIService
        from fcli.core.stores.fcpi import FCPIHistoryStore

        mock_scraper = AsyncMock()
        mock_scraper.fetch_auto_indicators.return_value = {
            "us_10y": {"value": 4.5, "date": "2026-07", "source_tag": "[live]"},
            "vix": {"value": None, "date": None, "source_tag": "[live]"},
            "hy_oas": {"value": None, "date": None, "source_tag": "[live]"},
            "term_premium": {"value": None, "date": None, "source_tag": "[live]"},
            "dxy": {"value": None, "date": None, "source_tag": "[live]"},
            "cn_10y": {"value": None, "date": None, "source_tag": "[live]"},
        }
        store = FCPIHistoryStore()
        service = FCPIService(fcpi_history_store=store, fcpi_scraper=mock_scraper)

        # 把杠杆层全部压到安全值，隔离"震源单红"的效应
        overrides = {
            "basis_trade": 0.0,
            "hf_treasury": 0.0,
            "private_credit": 0.0,
            "move": 50.0,
        }
        analysis = await service.get_fcpi_analysis(overrides=overrides)

        # 前置：确认测试场景成立 —— 震源均分确实被稀释到 <0.67
        assert analysis["dimensions"]["shock"]["score"] < 0.67
        # 震源有 1 个单指标🔴，杠杆层全绿
        assert analysis["dimensions"]["shock"]["red_count"] == 1
        assert analysis["dimensions"]["leverage"]["red_count"] == 0
        # 关键：不应是平静信号，应触发脆弱性高
        assert "暂无即时触发信号" not in analysis["warning"]
        assert "脆弱性高" in analysis["warning"]
