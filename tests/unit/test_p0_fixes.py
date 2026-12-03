"""P0 修复验证：StructuredLogger.timed / years_ago 闰日 / FileStorage 损坏条目告警。"""

from __future__ import annotations

import logging
from datetime import date

import pytest

from fcli.logger import StructuredLogger
from fcli.times import years_ago
from fcli.watchlist import FileStorage


def test_structured_logger_timed_success_and_error(caplog: pytest.LogCaptureFixture) -> None:
    slog = StructuredLogger("fcli.test_timed", level=logging.INFO)
    with caplog.at_level(logging.INFO, logger="fcli.test_timed"):
        with slog.timed("fetch", code="513100"):
            pass

    assert any("fetch completed" in r.message and "code=513100" in r.message for r in caplog.records)
    assert not any("fetch failed" in r.message for r in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="fcli.test_timed"):
        with pytest.raises(RuntimeError, match="boom"):
            with slog.timed("fetch", code="513100"):
                raise RuntimeError("boom")

    assert any("fetch failed" in r.message and "error=boom" in r.message for r in caplog.records)
    assert not any("fetch completed" in r.message for r in caplog.records)


def test_years_ago_handles_leap_day() -> None:
    assert years_ago(date(2024, 2, 29), 1) == date(2023, 2, 28)
    assert years_ago(date(2024, 2, 29), 4) == date(2020, 2, 29)
    assert years_ago(date(2026, 12, 3), 5) == date(2021, 12, 3)


@pytest.mark.asyncio
async def test_file_storage_logs_warning_on_corrupted_entries(tmp_path, caplog: pytest.LogCaptureFixture) -> None:
    storage = FileStorage()
    storage.storage_dir = tmp_path
    storage.storage_file = tmp_path / "watchlist.json"
    storage.storage_file.write_text(
        '{"assets": [{"code": "513100", "api_code": "sh513100", "name": "纳指ETF", "type": "FUND", "market": "CN"}, {"bad": 1}]}',
        encoding="utf-8",
    )

    with caplog.at_level(logging.WARNING, logger="fcli.watchlist"):
        assets = await storage.load()

    assert [a.code for a in assets] == ["513100"]
    assert any("skipped 1 invalid entries" in r.message for r in caplog.records)
