"""黄金月度复核域测试：解析、均线/回撤、宏观、IMF 同批国家口径、失败显性化、CLI。"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from fcli.cli import app
from fcli.gold import (
    GoldPriceBar,
    GoldService,
    GoldSnapshot,
    compute_cb_summary,
    compute_macro_metric,
    compute_price_summary,
    parse_ecb_usdcny,
    parse_fred_observations,
    parse_imf_sdmx,
    parse_sina_kline,
)


def test_parse_sina_and_compute_price_summary():
    # 构造 210 个连续交易日：前 200 天逐步抬升后见顶，最后 10 天回落到 200 日均线下方
    start = date(2025, 11, 1)
    rows = []
    for i in range(210):
        d = start + timedelta(days=i)
        if i < 150:
            close = 3000.0 + i * 10.0  # 最高到 4490
            high = close + 50.0
        else:
            close = 4490.0 - (i - 149) * 20.0  # 最低回落到 3290
            high = close + 10.0
        rows.append(
            {
                "date": d.isoformat(),
                "open": f"{close:.2f}",
                "high": f"{high:.2f}",
                "low": f"{close - 10:.2f}",
                "close": f"{close:.2f}",
            }
        )
    raw = f"/*<script>*/\nvar _x=({json.dumps(rows)});"
    bars = parse_sina_kline(raw)
    assert len(bars) == 210

    summary = compute_price_summary(bars, usdcny=7.0)
    assert summary.latest_date == start + timedelta(days=209)
    assert summary.close == pytest.approx(3290.0)
    assert summary.high_52w == pytest.approx(4540.0)
    assert summary.drawdown_from_52w_pct == pytest.approx((3290.0 / 4540.0 - 1) * 100)
    assert summary.ma200 is not None
    assert summary.above_ma200 is False
    assert summary.vs_ma200_pct is not None and summary.vs_ma200_pct < 0
    assert summary.cny_per_gram == pytest.approx(3290.0 * 7.0 / 31.1034768)


def test_parse_fred_and_ecb_macro_metrics():
    fred_payload = {
        "observations": [
            {"date": "2025-12-31", "value": "1.90"},
            {"date": "2026-06-15", "value": "."},
            {"date": "2026-10-15", "value": "2.95"},
            {"date": "2026-12-01", "value": "2.75"},
        ]
    }
    obs = parse_fred_observations(fred_payload)
    assert len(obs) == 3
    m = compute_macro_metric("DFII10", "10Y TIPS", "%", obs)
    assert m.latest_value == pytest.approx(2.75)
    assert m.ytd_change == pytest.approx(0.85)
    assert m.ytd_high == pytest.approx(2.95)

    ecb_payload = {
        "rates": {
            "2025-12-31": {"CNY": 7.00},
            "2026-12-01": {"CNY": 6.65},
        }
    }
    fx_obs = parse_ecb_usdcny(ecb_payload)
    fx = compute_macro_metric("USDCNY", "USDCNY", "", fx_obs)
    assert fx.latest_value == pytest.approx(6.65)
    assert fx.ytd_change_pct == pytest.approx(-5.0)


def test_parse_imf_sdmx_filters_aggregates_and_detects_two_quarter_sell():
    # 构造 25 个月（2024-09 .. 2026-09），含 G001 聚合码（应被过滤）和 CHN / POL 两真实国
    periods = []
    y, m = 2024, 9
    for _ in range(25):
        periods.append(f"{y:04d}-M{m:02d}")
        m += 1
        if m == 13:
            y += 1
            m = 1

    # 盎司数（1 吨 ≈ 32,150.7466 盎司）
    t2oz = 1000.0 / 0.0311034768
    # CHN：2024-09..2026-03 增持，但 2026Q2 (03->06) 与 2026Q3 (06->09) 净卖出
    chn_t = [2000.0 + i * 2.0 for i in range(19)] + [2035.0, 2030.0, 2025.0, 2020.0, 2015.0, 2010.0]
    pol_t = [400.0 + i * 1.0 for i in range(19)] + [418.0, 417.0, 416.0, 415.0, 414.0, 413.0]
    agg_t = [99999.0] * 25

    payload = {
        "data": {
            "structures": [
                {
                    "dimensions": {
                        "series": [
                            {
                                "id": "REF_AREA",
                                "values": [
                                    {"id": "G001"},
                                    {"id": "BIS"},
                                    {"id": "CHN"},
                                    {"id": "POL"},
                                    {"id": "GBR"},
                                ],
                            }
                        ],
                        "observation": [
                            {
                                "id": "TIME_PERIOD",
                                "values": [{"value": p} for p in periods],
                            }
                        ],
                    }
                }
            ],
            "dataSets": [
                {
                    "structure": 0,
                    "series": {
                        "0": {"observations": {str(i): [agg_t[i] * t2oz] for i in range(25)}},
                        "1": {"observations": {str(i): [agg_t[i] * t2oz] for i in range(25)}},
                        "2": {"observations": {str(i): [chn_t[i] * t2oz] for i in range(25)}},
                        "3": {"observations": {str(i): [pol_t[i] * t2oz] for i in range(25)}},
                        "4": {"observations": {str(i): [310.0 * t2oz] for i in range(25)}},
                    },
                }
            ],
        }
    }

    by_country = parse_imf_sdmx(payload)
    assert "G001" not in by_country
    assert "BIS" not in by_country
    assert set(by_country) == {"CHN", "POL", "GBR"}

    cb = compute_cb_summary(by_country)
    assert cb.base_period == "2026-09"
    assert cb.same_country_count == 3
    # 2026Q2 (03->06) 和 2026Q3 (06->09) 均为净卖出 → 触发卖出信号 ②
    assert cb.two_quarter_net_sell is True
    assert len(cb.china_recent) == 6
    assert cb.china_recent[-1].period == "2026-09"
    assert cb.china_recent[-1].mom_tonnes == pytest.approx(-5.0, abs=0.01)


@pytest.mark.asyncio
async def test_gold_service_reports_partial_failure_explicitly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    svc = GoldService()
    monkeypatch.setattr("fcli.gold.config.fred_api_key", "")

    async def fake_sina(symbol: str = "XAU"):
        bars = [
            GoldPriceBar(trade_date=date(2025, 12, 31), open=4300, high=4320, low=4280, close=4318.8),
            GoldPriceBar(trade_date=date(2026, 12, 2), open=3600, high=3620, low=3580, close=3608.1),
        ]
        return bars, "raw-sina"

    async def fake_ecb(since_year: int):
        raise RuntimeError("ECB timeout")

    monkeypatch.setattr(svc, "fetch_sina_xau", fake_sina)
    monkeypatch.setattr(svc, "fetch_ecb_usdcny", fake_ecb)

    snap = await svc.fetch_snapshot(include_imf=False, save_dir=tmp_path)
    assert snap.price is not None
    assert snap.price.close == pytest.approx(3608.1)
    assert (tmp_path / "sina-XAU.txt").exists()
    # R12：未配置 FRED key 与 ECB 失败都必须显性出现在 errors
    assert any("FRED" in e for e in snap.errors)
    assert any("ECB" in e for e in snap.errors)


def test_cli_gold_command_renders_output(monkeypatch: pytest.MonkeyPatch):
    snap = GoldSnapshot(
        fetched_date=date(2026, 12, 3),
        price=compute_price_summary(
            [
                GoldPriceBar(trade_date=date(2025, 12, 31), open=4300, high=4350, low=4280, close=4318.8),
                GoldPriceBar(trade_date=date(2026, 12, 2), open=3600, high=3620, low=3590, close=3608.1),
            ],
            usdcny=6.66,
        ),
        errors=["FRED: 模拟告警"],
    )
    called: list[dict[str, object]] = []

    async def fake_fetch(*, include_imf: bool = True, save_dir: Path | None = None) -> GoldSnapshot:
        called.append({"include_imf": include_imf, "save_dir": save_dir})
        return snap

    def fake_run_command(coro, _error_msg: str):
        # 避免在 session 级 pytest-asyncio 循环里调 asyncio.run() 清空主线程 event loop
        coro.close()
        return snap

    monkeypatch.setattr("fcli.cli.gold_service.fetch_snapshot", fake_fetch)
    monkeypatch.setattr("fcli.cli.run_command", fake_run_command)
    res = CliRunner().invoke(app, ["gold", "--skip-imf"])
    assert res.exit_code == 0
    assert "3,608.10" in res.output
    assert "模拟告警" in res.output
    assert called == []  # fake_run_command 已接管执行路径
