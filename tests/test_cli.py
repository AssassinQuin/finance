"""命令面固化：暴露 fcli(默认行情) / watchlist / premium / gold 四个入口。"""

from typer.testing import CliRunner

from fcli.cli import app

runner = CliRunner()


def test_help_lists_expected_commands():
    r = runner.invoke(app, ["-h"])
    assert r.exit_code == 0
    out = r.output
    assert "watchlist" in out and "premium" in out and "gold" in out
    for gone in ("fx", "search", "detail", "update", "market", "history"):
        assert gone not in out, f"removed command {gone} still present"


def test_gold_help_mentions_options():
    r = runner.invoke(app, ["gold", "-h"])
    assert r.exit_code == 0
    assert "--skip-imf" in r.output
    assert "--save" in r.output


def test_premium_help_mentions_since():
    r = runner.invoke(app, ["premium", "-h"])
    assert r.exit_code == 0
    assert "--since" in r.output


def test_watchlist_subcommands():
    r = runner.invoke(app, ["watchlist", "-h"])
    assert r.exit_code == 0
    for sub in ("add", "rm", "ls", "clear"):
        assert sub in r.output
