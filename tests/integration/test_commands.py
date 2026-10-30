"""Integration tests for CLI commands."""

import pytest
from click.testing import CliRunner
from typer.main import get_command

from fcli.main import app


@pytest.fixture
def runner():
    """CLI test runner."""
    return CliRunner()


cli = get_command(app)


class TestGoldCommand:
    """Integration tests for gold command."""

    def test_gold_command_success(self, runner):
        """Test gold command executes successfully."""
        result = runner.invoke(cli, ["gold"])
        assert result.exit_code == 0
        assert "央行黄金储备" in result.output or "Central Bank Gold Reserves" in result.output

    def test_gold_command_with_update(self, runner):
        """Test gold command with update flag."""
        result = runner.invoke(cli, ["gold", "-u"])
        assert result.exit_code == 0


class TestFXCommand:
    """Integration tests for fx command."""

    def test_fx_command_default(self, runner):
        """Test fx command with default parameters."""
        result = runner.invoke(cli, ["fx"])
        assert result.exit_code == 0
        assert "USD" in result.output or "汇率" in result.output

    def test_fx_command_specific_pair(self, runner):
        """Test fx command with specific currency pair."""
        result = runner.invoke(cli, ["fx", "USD", "CNY"])
        assert result.exit_code == 0


class TestWatchlistCommand:
    """Integration tests for watchlist commands."""

    def test_watchlist_list(self, runner):
        """Test watchlist list command."""
        result = runner.invoke(cli, ["watchlist"])
        assert result.exit_code == 0
