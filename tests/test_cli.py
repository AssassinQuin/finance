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


def test_help_mentions_refresh():
    r = runner.invoke(app, ["-h"])
    assert r.exit_code == 0
    assert "--refresh" in r.output


def test_refresh_flag_forces_sync(monkeypatch):
    """--refresh 必须把 force=True 传到 _query；不带参数时 force=False。

    _query / run_command 均替换为同步桩：真 run_command 走 asyncio.run，会清掉主线程事件循环，
    污染同会话后续的 pytest-asyncio 用例（session 级 loop）。
    """
    seen: list[bool] = []
    monkeypatch.setattr("fcli.cli._query", lambda *, force=False: seen.append(force))
    monkeypatch.setattr("fcli.cli.run_command", lambda coro, error_msg: None)
    assert runner.invoke(app, ["--refresh"]).exit_code == 0
    assert runner.invoke(app, []).exit_code == 0
    assert seen == [True, False]
