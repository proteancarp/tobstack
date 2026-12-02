"""Pydantic request and response schemas for the API (later groups extend this file)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BootstrapResponse(_Out):
    new_session: bool
    notice: str | None = None


class BriefResponse(_Out):
    title: str
    summary: str
    dashboard_figure_minor_units: int
    dashboard_figure_display: str
    finance_dispute: str
    business_rules: list[str]
    currency_note: str


class ColumnOut(_Out):
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool
    references: str | None
    description: str


class TableOut(_Out):
    name: str
    description: str
    columns: list[ColumnOut]


class SchemaResponse(_Out):
    tables: list[TableOut]


class QueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sql_text: str


class AuditFindingOut(_Out):
    rule_id: str
    matched_part: str
    reason: str


class AuditOut(_Out):
    outcome: str
    findings: list[AuditFindingOut]
    inconclusive_rules: list[str]
    unsupported_reason: str | None = None
    notice: str | None = None


class QueryRecordSummary(_Out):
    id: str
    context: str
    query_text: str
    submitted_at: datetime
    outcome: str
    duration_ms: int
    row_count: int | None
    truncated: bool
    total_row_count: int | None
    total_row_count_known: bool
    error_message: str | None
    retry_after_s: int | None
    audit: AuditOut


class QueryRecordDetail(QueryRecordSummary):
    columns: list[str] | None
    rows: list[list[Any]] | None
    truncation_message: str | None = None
    rejection_category: str | None = None


class QueryHistoryResponse(_Out):
    items: list[QueryRecordSummary]
