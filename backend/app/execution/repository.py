"""Session-scoped, append-only persistence of Execution_Records (Requirements 5.1 to 5.5).

Only INSERT and SELECT are issued; lab_app has no UPDATE or DELETE on this table.
Every function requires session_id and resolves rows by (session_id, id).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=str)


def _jsonb(obj: Any) -> Jsonb:
    return Jsonb(obj, dumps=_dumps)


@dataclass(frozen=True)
class NewExecutionRecord:
    id: UUID
    session_id: UUID
    context: str
    query_text: str
    submitted_at: datetime
    outcome: str
    duration_ms: int
    row_count: int | None
    truncated: bool
    total_row_count: int | None
    error_message: str | None
    columns: list[str] | None
    rows: list[Any] | None
    audit_outcome: str
    audit_unsupported_reason: str | None
    audit_findings: list[dict[str, str]]
    audit_inconclusive: list[str]
    retry_after_s: int | None


@dataclass(frozen=True)
class StoredExecutionRecord:
    id: UUID
    session_id: UUID
    context: str
    query_text: str
    submitted_at: datetime
    outcome: str
    duration_ms: int
    row_count: int | None
    truncated: bool
    total_row_count: int | None
    error_message: str | None
    columns: list[str] | None
    rows: list[Any] | None
    audit_outcome: str
    audit_unsupported_reason: str | None
    audit_findings: list[dict[str, str]]
    audit_inconclusive: list[str]
    retry_after_s: int | None


_COLUMNS = (
    "id, session_id, context, query_text, submitted_at, outcome, duration_ms, row_count, "
    "truncated, total_row_count, error_message, columns_json, rows_json, audit_outcome, "
    "audit_unsupported_reason, audit_findings_json, audit_inconclusive_json, retry_after_s"
)


async def insert_execution_record(conn: AsyncConnection, rec: NewExecutionRecord) -> None:
    """Append one record. Call inside the caller's transaction."""
    await conn.execute(
        f"INSERT INTO app.execution_records ({_COLUMNS}) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            rec.id, rec.session_id, rec.context, rec.query_text, rec.submitted_at,
            rec.outcome, rec.duration_ms, rec.row_count, rec.truncated, rec.total_row_count,
            rec.error_message,
            _jsonb(rec.columns) if rec.columns is not None else None,
            _jsonb(rec.rows) if rec.rows is not None else None,
            rec.audit_outcome, rec.audit_unsupported_reason,
            _jsonb(rec.audit_findings), _jsonb(rec.audit_inconclusive), rec.retry_after_s,
        ),
    )


def _to_stored(row: dict[str, Any]) -> StoredExecutionRecord:
    return StoredExecutionRecord(
        id=row["id"], session_id=row["session_id"], context=row["context"],
        query_text=row["query_text"], submitted_at=row["submitted_at"], outcome=row["outcome"],
        duration_ms=row["duration_ms"], row_count=row["row_count"], truncated=row["truncated"],
        total_row_count=row["total_row_count"], error_message=row["error_message"],
        columns=row["columns_json"], rows=row["rows_json"],
        audit_outcome=row["audit_outcome"],
        audit_unsupported_reason=row["audit_unsupported_reason"],
        audit_findings=row["audit_findings_json"],
        audit_inconclusive=row["audit_inconclusive_json"],
        retry_after_s=row["retry_after_s"],
    )


async def list_execution_records(
    conn: AsyncConnection, session_id: UUID, *, limit: int | None = None, offset: int = 0
) -> list[StoredExecutionRecord]:
    """The session's Query_History in chronological order (oldest first)."""
    sql = (
        f"SELECT {_COLUMNS} FROM app.execution_records WHERE session_id = %s "
        "ORDER BY submitted_at, id OFFSET %s"
    )
    params: list[Any] = [session_id, offset]
    if limit is not None:
        sql += " LIMIT %s"
        params.append(limit)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, params)
        return [_to_stored(r) for r in await cur.fetchall()]


async def get_execution_record(
    conn: AsyncConnection, session_id: UUID, record_id: UUID
) -> StoredExecutionRecord | None:
    """None when the record does not exist or belongs to another session (identical)."""
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            f"SELECT {_COLUMNS} FROM app.execution_records WHERE session_id = %s AND id = %s",
            (session_id, record_id),
        )
        row = await cur.fetchone()
    return _to_stored(row) if row else None
