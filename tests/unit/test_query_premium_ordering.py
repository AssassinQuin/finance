"""_query 溢价列读取顺序：必须在 auto_refresh 之后读 DB（与百分位列同源同步）。

回归背景：溢价列原在 _auto_refresh 之前读取，显示的是上一次运行落库的旧值，
与同一张表内 refresh 之后读取的百分位列不同步（NAV 新公布当天的第一跑必现）。
"""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import fcli.cli as cli
from fcli.models import Asset, AssetType, DataKind, Market, Quote


def _patch(monkeypatch, calls: list[str], tmp_path) -> None:
    asset = Asset(code="159612", api_code="159612", name="159612", market=Market.CN, type=AssetType.FUND)
    quote = Quote(
        code="159612",
        name="159612",
        price=1.997,
        change_percent=-3.2,
        update_time=datetime.now(),
        market=Market.CN,
        type=AssetType.FUND,
        data_kind=DataKind.REALTIME,
    )

    wl = MagicMock()
    wl.list_assets = AsyncMock(return_value=[asset])
    monkeypatch.setattr(cli, "watchlist_service", wl)

    qs = MagicMock()
    qs.fetch_all = AsyncMock(return_value=[quote])
    monkeypatch.setattr(cli, "quote_service", qs)

    # 真实临时库：_query 里的 10Y/估值改为读库后，需要一个已初始化的 SQLite 会话
    real_session = cli.db.session
    monkeypatch.setattr(cli.db, "session", lambda: real_session(tmp_path / "order.db"))

    prem = MagicMock()

    async def _update_history(codes, start_date=None, *, incremental=False):
        calls.append("refresh")
        return []

    async def _get_latest(codes):
        calls.append("read")
        return []

    prem.update_history = _update_history
    prem.get_latest = _get_latest
    prem.get_series = AsyncMock(return_value=[])
    monkeypatch.setattr(cli, "premium_service", prem)

    hs = MagicMock()
    hs.backfill = AsyncMock(return_value={})
    hs.record_from_quotes = AsyncMock(return_value=0)
    hs.get_series = AsyncMock(return_value=[])
    monkeypatch.setattr(cli, "history_service", hs)

    monkeypatch.setattr(cli, "_auto_rates", AsyncMock(return_value=0))
    monkeypatch.setattr(cli, "_auto_valuations", AsyncMock(return_value=0))
    monkeypatch.setattr(cli.ConsolePresenter, "print_compact_signal_table", MagicMock())
    monkeypatch.setattr(cli.ConsolePresenter, "print_info", MagicMock())


async def test_query_reads_premium_after_auto_refresh(monkeypatch, tmp_path):
    calls: list[str] = []
    _patch(monkeypatch, calls, tmp_path)
    await cli._query(force=True)
    assert "refresh" in calls and "read" in calls
    assert calls.index("refresh") < calls.index("read"), f"premium 应在 auto_refresh 之后读取，实际顺序: {calls}"
