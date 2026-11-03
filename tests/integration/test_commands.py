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


class TestWatchlistCommand:
    """Integration tests for watchlist commands."""

    def test_watchlist_list(self, runner):
        """Test watchlist list command."""
        result = runner.invoke(cli, ["watchlist"])
        assert result.exit_code == 0
