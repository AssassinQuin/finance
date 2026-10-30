"""Integration tests for the top-level CLI surface."""

from fcli.main import app


def test_top_level_only_exposes_core_commands():
    """FCLI keeps daily-use commands visible and hides research/maintenance apps."""
    command_names = [group.name for group in app.registered_groups]

    assert command_names == ["watchlist", "market", "gold", "fx"]
