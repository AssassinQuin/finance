"""FCPI (Financial Crisis Pressure Index) store for snapshot history."""

from datetime import date

from ..database import Database
from ..models import FCPIHistory
from .base import BaseStore


class FCPIHistoryStore(BaseStore[FCPIHistory]):
    """Store for FCPI daily snapshots (one row per day, upsert by snapshot_date)."""

    def _row_to_model(self, row) -> FCPIHistory:
        d = dict(row)
        return FCPIHistory(
            id=d.get("id"),
            snapshot_date=d["snapshot_date"],
            total_score=float(d.get("total_score", 0)),
            level=d.get("level", "平静"),
            dimension_scores=d.get("dimension_scores", "") or "",
            indicators_json=d.get("indicators_json", "") or "",
        )

    async def ensure_schema(self) -> None:
        if not Database.is_enabled():
            return

        await Database.execute("""
            CREATE TABLE IF NOT EXISTS fcpi_history (
                id SERIAL PRIMARY KEY,
                snapshot_date DATE NOT NULL UNIQUE,
                total_score NUMERIC(6, 2) NOT NULL,
                level VARCHAR(20) DEFAULT '平静',
                dimension_scores TEXT DEFAULT '',
                indicators_json TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        try:
            await Database.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS fcpi_history_snapshot_idx ON fcpi_history (snapshot_date)"
            )
        except Exception:
            pass

    async def save_snapshot(self, record: FCPIHistory) -> bool:
        """Upsert 当天快照（同一天重跑覆盖）"""
        if not Database.is_enabled():
            return False

        return await self._safe_execute(
            """
            INSERT INTO fcpi_history (snapshot_date, total_score, level, dimension_scores, indicators_json)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (snapshot_date) DO UPDATE SET
                total_score = EXCLUDED.total_score,
                level = EXCLUDED.level,
                dimension_scores = EXCLUDED.dimension_scores,
                indicators_json = EXCLUDED.indicators_json
            """,
            record.snapshot_date,
            record.total_score,
            record.level,
            record.dimension_scores,
            record.indicators_json,
            error_msg=f"Failed to save FCPI snapshot for {record.snapshot_date}",
        )

    async def get_history(self, limit: int = 30) -> list[FCPIHistory]:
        """取最近 N 条快照（按日期升序，便于画趋势图）"""
        return await self._fetch_all(
            """
            SELECT id, snapshot_date, total_score, level, dimension_scores, indicators_json
            FROM fcpi_history
            ORDER BY snapshot_date DESC
            LIMIT $1
            """,
            limit,
        )

    async def get_latest_date(self) -> date | None:
        row = await self._fetch_raw_one(
            "SELECT MAX(snapshot_date) as latest_date FROM fcpi_history"
        )
        return row["latest_date"] if row else None
