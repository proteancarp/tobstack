"""Append-only, session-scoped persistence for report submissions (lab_app: SELECT/INSERT)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.report.models import StoredReport
from app.sessions.repository_base import SessionScopedRepository

_COLS = ("id, session_id, submitted_at, outcome, selected_cause, explanation, "
         "corrected_figure_minor_units, missing_items_json, figure_matches, cause_matches")


class ReportRepository(SessionScopedRepository):
    def __init__(self, conn: AsyncConnection, session_id: UUID) -> None:
        super().__init__(session_id)
        self.conn = conn

    async def insert_submission(self, *, outcome: str, selected_cause: str | None,
                                explanation: str | None, figure: int | None,
                                missing_items: list[dict] | None, figure_matches: bool | None,
                                cause_matches: bool | None) -> StoredReport:
        """One INSERT carrying inputs and outcome (no insert-then-update)."""
        rid, now = uuid4(), datetime.now(timezone.utc)
        await self.conn.execute(
            f"INSERT INTO app.report_submissions ({_COLS}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (rid, self.session_id, now, outcome, selected_cause, explanation, figure,
             Jsonb(missing_items) if missing_items is not None else None,
             figure_matches, cause_matches))
        return StoredReport(rid, self.session_id, now, outcome, selected_cause, explanation,
                            figure, missing_items, figure_matches, cause_matches)

    async def insert_evidence(self, report_id: UUID, execution_record_id: UUID, role: str,
                              distractor_id: str | None, note: str) -> None:
        await self.conn.execute(
            "INSERT INTO app.report_evidence (id, session_id, report_submission_id, "
            "execution_record_id, role, distractor_id, note) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (uuid4(), self.session_id, report_id, execution_record_id, role, distractor_id, note))

    async def insert_hypothesis_snapshot(self, report_id: UUID, node_id: UUID,
                                         final_status: str) -> None:
        await self.conn.execute(
            "INSERT INTO app.report_hypotheses (session_id, report_submission_id, "
            "reasoning_node_id, final_status) VALUES (%s,%s,%s,%s)",
            (self.session_id, report_id, node_id, final_status))

    async def get(self, report_id: UUID) -> StoredReport | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(f"SELECT {_COLS} FROM app.report_submissions "
                              "WHERE session_id=%s AND id=%s", (self.session_id, report_id))
            row = await cur.fetchone()
        return self._row(row) if row else None

    async def latest(self) -> StoredReport | None:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(f"SELECT {_COLS} FROM app.report_submissions WHERE session_id=%s "
                              "ORDER BY submitted_at DESC, id DESC LIMIT 1", (self.session_id,))
            row = await cur.fetchone()
        return self._row(row) if row else None

    async def list_evidence(self, report_id: UUID) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT e.role, e.distractor_id, e.execution_record_id, e.note FROM "
                "app.report_evidence e WHERE e.session_id=%s AND e.report_submission_id=%s "
                "ORDER BY e.role DESC, e.distractor_id, e.id", (self.session_id, report_id))
            return await cur.fetchall()

    async def list_hypothesis_snapshot(self, report_id: UUID) -> list[dict]:
        async with self.conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT h.reasoning_node_id, n.claim, n.rationale, n.confidence, h.final_status "
                "FROM app.report_hypotheses h JOIN app.reasoning_nodes n "
                "ON n.session_id=h.session_id AND n.id=h.reasoning_node_id "
                "WHERE h.session_id=%s AND h.report_submission_id=%s ORDER BY n.created_at, n.id",
                (self.session_id, report_id))
            return await cur.fetchall()

    @staticmethod
    def _row(r: dict) -> StoredReport:
        return StoredReport(r["id"], r["session_id"], r["submitted_at"], r["outcome"],
                            r["selected_cause"], r["explanation"],
                            r["corrected_figure_minor_units"], r["missing_items_json"],
                            r["figure_matches"], r["cause_matches"])
