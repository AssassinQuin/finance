"""Unit tests for watchlist commands."""

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fcli.cli import _add, _query, _rm, _signal, _SyncReport
from tests.unit.conftest import make_sample_asset, make_sample_quote


@pytest.fixture
def mock_container():
    """v6：container 已删，patch commands 模块内的域单例名。"""
    mock = MagicMock()
    mock.watchlist_service = AsyncMock()
    mock.quote_service = AsyncMock()
    mock.premium_service = AsyncMock()
    mock.history_service = AsyncMock()
    mock.file_cache = MagicMock()
    # 同步门控 stub：命令级单测不联网（门控自身由 test_sync_gate.py 用真 SQLite 覆盖）
    mock.sync = AsyncMock(
        return_value=_SyncReport(synced=[], failed=[], earliest_synced_at=datetime(2026, 12, 4, 1, 0))
    )
    with patch.multiple(
        "fcli.cli",
        watchlist_service=mock.watchlist_service,
        quote_service=mock.quote_service,
        premium_service=mock.premium_service,
        history_service=mock.history_service,
        file_cache=mock.file_cache,
        _sync_if_stale=mock.sync,
    ):
        yield mock


@pytest.fixture
def mock_presenter():
    with patch("fcli.cli.ConsolePresenter") as mock:
        yield mock


class TestQuery:
    async def test_query_with_assets(self, mock_container, mock_presenter):
        asset1 = make_sample_asset("600519")
        asset2 = make_sample_asset("000858", "五粮液")
        quote1 = make_sample_quote("600519")
        quote2 = make_sample_quote("000858", "五粮液")
        mock_container.watchlist_service.list_assets.return_value = [asset1, asset2]
        mock_container.quote_service.fetch_all.return_value = [quote1, quote2]
        await _query()
        mock_container.watchlist_service.list_assets.assert_called_once()
        mock_container.quote_service.fetch_all.assert_called_once_with([asset1, asset2])
        mock_container.sync.assert_awaited_once_with([asset1, asset2], force=False)
        mock_presenter.print_compact_signal_table.assert_called_once()

    async def test_query_empty_watchlist(self, mock_container, mock_presenter):
        mock_container.watchlist_service.list_assets.return_value = []
        await _query()
        mock_container.watchlist_service.list_assets.assert_called_once()
        mock_presenter.print_warning.assert_called_once()
        assert "自选股列表为空" in mock_presenter.print_warning.call_args[0][0]
        mock_presenter.print_compact_signal_table.assert_not_called()


class TestSignal:
    async def test_signal_uses_sync_gate_and_prints_summary(self, mock_container, mock_presenter):
        """signal 与 fin 共用同步门控，并把汇总行打在最后。"""
        asset = make_sample_asset("600519")
        mock_container.watchlist_service.list_assets.return_value = [asset]
        mock_container.quote_service.fetch_all.return_value = [make_sample_quote("600519")]
        mock_container.sync.return_value = _SyncReport(earliest_synced_at=datetime(2026, 12, 4, 1, 12))

        await _signal()

        mock_container.sync.assert_awaited_once_with([asset], force=False)
        mock_presenter.print_signal_table.assert_called_once()
        assert mock_presenter.print_info.call_args_list[-1][0][0] == (
            "读本地库 · 上次同步 12-04 09:12（12 小时内不重拉；fin --refresh 强制更新）"
        )


class TestAdd:
    async def test_add_assets(self, mock_container, mock_presenter):
        mock_container.watchlist_service.add_assets.return_value = 3
        result = await _add(["600519", "000858", "AAPL"])
        assert result == 3
        mock_container.watchlist_service.add_assets.assert_called_once_with(["600519", "000858", "AAPL"])


class TestRm:
    async def test_remove_assets(self, mock_container, mock_presenter):
        mock_container.watchlist_service.remove_assets.return_value = 2
        result = await _rm(["600519", "000858"])
        assert result == 2
        mock_container.watchlist_service.remove_assets.assert_called_once_with(["600519", "000858"])


class TestAddBackfill:
    async def test_add_triggers_history_backfill_for_new_code(self, mock_container, mock_presenter):
        """v6：add 新代码后自动回填历史（失败不阻塞 add，R12 留痕）。"""
        from fcli.cli import _add_by_code

        mock_container.watchlist_service.add_assets.return_value = 1
        mock_container.history_service.backfill.return_value = {"513100": 730}
        mock_container.watchlist_service.list_assets.return_value = [make_sample_asset("513100", "纳指ETF")]

        await _add_by_code("513100")

        mock_container.history_service.backfill.assert_awaited_once()

    async def test_add_existing_code_skips_backfill(self, mock_container, mock_presenter):
        from fcli.cli import _add_by_code

        mock_container.watchlist_service.add_assets.return_value = 0  # 已存在

        await _add_by_code("513100")

        mock_container.history_service.backfill.assert_not_awaited()


class TestAddBackfillIntegration:
    async def test_add_backfill_persists_rows_real_db(self, monkeypatch, tmp_path):
        """C1 回归：add 后回填必须真实落库（真 SQLite，stub 数据源，无网络）。"""
        from datetime import date as d

        from fcli import db
        from fcli.cli import _add_by_code
        from fcli.history import history_service
        from fcli.models import Asset
        from fcli.watchlist import watchlist_service as wl

        # OTC 基金代码 → backfill 走 nav 路径（stub 覆盖，无网络）
        asset = Asset(code="003376", api_code="003376", name="广发中债7-10年国开行A", market="CN", type="FUND")

        class _StubNav:
            async def fetch_nav_history(self, a, start_date=None):
                from fcli.sources.fund_nav import NavPoint

                return [
                    NavPoint(nav=1.9, date=d(2026, 10, 29)),
                    NavPoint(nav=1.8983, date=d(2026, 10, 30)),
                ]

        async def _add_ok(codes):
            return 1

        async def _list_one():
            return [asset]

        monkeypatch.setattr(wl, "add_assets", _add_ok)
        monkeypatch.setattr(wl, "list_assets", _list_one)
        monkeypatch.setattr(history_service, "_fund_nav_source", _StubNav())

        await _add_by_code("003376")

        # 回填落在默认库（FCLI_DATA_DIR，conftest 已指 tmp）

        async with db.session():
            n = await db.fetch_one("SELECT COUNT(*) AS n FROM asset_price_history WHERE code = '003376'")
        assert n["n"] >= 1, "回填数据未落库（C1 回归）"


class TestAutoRefresh:
    async def test_auto_refresh_incremental_by_default_full_on_demand(self, monkeypatch, mock_presenter):
        """fin 到期同步：两类都按代码增量，起点兜底仍是 5 年前；full=True 才全量重拉。"""
        from datetime import date

        from fcli import cli
        from fcli.models import Asset

        assets = [
            Asset(code="159659", api_code="159659", name="纳指", market="CN", type="FUND"),
            Asset(code="003376", api_code="003376", name="场外债", market="CN", type="FUND"),
        ]
        calls = {}

        async def _upd(codes, start_date=None, *, incremental=False):
            calls["premium"] = (codes, start_date, incremental)
            return []

        async def _bf(assets_, since=None, *, incremental=False):
            calls["backfill"] = (sorted(a.code for a in assets_), since, incremental)
            return {}

        monkeypatch.setattr(cli.premium_service, "update_history", _upd)
        monkeypatch.setattr(cli.history_service, "backfill", _bf)
        five_years = date.today().replace(year=date.today().year - 5)

        await cli._auto_refresh(assets)

        assert calls["premium"] == (["159659"], five_years, True)  # 只场内 ETF
        assert calls["backfill"] == (["003376", "159659"], five_years, True)  # 全部资产

        await cli._auto_refresh(assets, full=True)

        assert calls["premium"][2] is False and calls["backfill"][2] is False

    async def test_auto_refresh_failure_does_not_raise(self, monkeypatch, mock_presenter):
        from fcli import cli
        from fcli.models import Asset

        asset = Asset(code="159659", api_code="159659", name="纳指", market="CN", type="FUND")

        async def _boom(*a, **k):
            raise RuntimeError("network down")

        monkeypatch.setattr(cli.premium_service, "update_history", _boom)
        monkeypatch.setattr(cli.history_service, "backfill", _boom)
        await cli._auto_refresh([asset])  # 不抛：R12 warning 但行情照常


class TestPercentileRows:
    async def test_percentile_rows_etf_premium_and_otc_price(self, monkeypatch, tmp_path):
        """ETF 用溢价序列、场外用价格序列，给今年/3年/5年三窗口百分位。"""

        from fcli import cli, db
        from fcli.models import Asset

        assets = [
            Asset(code="159659", api_code="159659", name="纳指", market="CN", type="FUND"),
            Asset(code="003376", api_code="003376", name="场外债", market="CN", type="FUND"),
        ]
        # 溢价序列：今年高位
        prem_rows = [(f"2026-{m:02d}-15", 10.0 + m) for m in range(1, 11)] + [("2023-06-15", 1.0), ("2021-06-15", 2.0)]
        # 价格序列：场外债 5 年缓涨
        price_rows = [(f"2022-{m:02d}-15", 1.0 + m * 0.01) for m in range(1, 11)] + [("2026-10-30", 1.5)]

        async with db.session(tmp_path / "pct.db"):
            await db.execute_many(
                "INSERT OR REPLACE INTO etf_premium_history (etf_code, trade_date, close_price, nav, premium_rate)"
                " VALUES (?, ?, ?, ?, ?)",
                [("159659", d, 1.0, 1.0, r) for d, r in prem_rows],
            )
            await db.execute_many(
                "INSERT OR REPLACE INTO asset_price_history (code, trade_date, price, data_kind, source)"
                " VALUES (?, ?, ?, ?, ?)",
                [("003376", d, p, "nav", "test") for d, p in price_rows],
            )
            rows = await cli._percentile_rows(assets)

        assert set(rows) == {"159659", "003376"}
        for _code, w in rows.items():
            assert set(w) == {"ytd", "one_year", "three_year", "five_year"}
        # 159659 最新溢价 20（今年最高）→ 今年百分位 100
        assert rows["159659"]["ytd"] == 100.0
