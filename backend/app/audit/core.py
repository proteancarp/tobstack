"""Auditor core: result types, outcome precedence and entry points.

Pure and deterministic; uses no AI or external service (Requirements 7.10, 7.11).
The Auditor reports rule matches only and never asserts a query is correct (7.12).

Precedence (7.5 to 7.9): Unsupported, then Findings, then Inconclusive, then
No_Findings.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum

from app.sql.validator import (
    DEFAULT_MAX_QUERY_CHARS,
    RejectionCategory,
    ValidationResult,
    validate_sql,
)

from .registry import (
    AuditContext,
    AuditRule,
    RuleStatus,
    get_rules,
)
from .scope import analyze_query

NO_FINDINGS_NOTICE = (
    "No audit rule matched this query. This does not prove the query is correct."
)

REASON_TOO_LONG = "query text exceeds the maximum length"
REASON_UNPARSEABLE = "the query cannot be parsed"
REASON_UNANALYSABLE = "the query contains a construct the Auditor cannot analyse"
REASON_RULE_ERROR = "the rule could not be evaluated for this query"


class AuditOutcome(str, Enum):
    FINDINGS = "Findings"
    NO_FINDINGS = "No_Findings"
    UNSUPPORTED = "Unsupported"
    INCONCLUSIVE = "Inconclusive"


@dataclass(frozen=True)
class AuditFinding:
    rule_id: str
    matched_part: str
    reason: str

    def sort_key(self) -> tuple[str, str, str]:
        return (self.rule_id, self.matched_part, self.reason)


@dataclass(frozen=True)
class AuditResult:
    outcome: AuditOutcome
    findings: tuple[AuditFinding, ...] = ()
    inconclusive_rules: tuple[str, ...] = ()
    unsupported_reason: str | None = None
    notice: str | None = None


def unsupported(reason: str) -> AuditResult:
    return AuditResult(outcome=AuditOutcome.UNSUPPORTED, unsupported_reason=reason)


def unsupported_reason_for(validation: ValidationResult) -> str:
    """Design mapping table: reason recorded for a submission the Validator rejected."""
    if validation.category is RejectionCategory.QUERY_TOO_LONG:
        return REASON_TOO_LONG
    if validation.category is RejectionCategory.UNPARSEABLE:
        return REASON_UNPARSEABLE
    if validation.category is not None:
        return validation.category.value
    return REASON_UNANALYSABLE


def combine(
    findings: Sequence[AuditFinding], inconclusive_rules: Sequence[str]
) -> AuditResult:
    """Apply precedence Findings > Inconclusive > No_Findings with stable ordering."""
    ordered = tuple(sorted(set(findings), key=AuditFinding.sort_key))
    inc = tuple(sorted(set(inconclusive_rules)))
    if ordered:
        return AuditResult(AuditOutcome.FINDINGS, findings=ordered, inconclusive_rules=inc)
    if inc:
        return AuditResult(AuditOutcome.INCONCLUSIVE, inconclusive_rules=inc)
    return AuditResult(AuditOutcome.NO_FINDINGS, notice=NO_FINDINGS_NOTICE)


def audit_validated(
    validation: ValidationResult, rules: Sequence[AuditRule] | None = None
) -> AuditResult:
    """Audit the outcome of validation. Never raises."""
    if not validation.ok or validation.ast is None:
        return unsupported(unsupported_reason_for(validation))
    try:
        analysis = analyze_query(validation.ast)
    except Exception:
        return unsupported(REASON_UNANALYSABLE)

    ctx = AuditContext(ast=validation.ast, analysis=analysis)
    findings: list[AuditFinding] = []
    inconclusive: list[str] = []
    for rule in (get_rules() if rules is None else sorted(rules, key=lambda r: str(r.rule_id))):
        rid = str(getattr(rule.rule_id, "value", rule.rule_id))
        try:
            results = list(rule.evaluate(ctx))
        except Exception:
            inconclusive.append(rid)  # a rule that cannot run is treated as undetermined
            continue
        for r in results:
            if r.status is RuleStatus.MATCH:
                findings.append(AuditFinding(r.rule_id, r.matched_part, r.reason))
            else:
                inconclusive.append(r.rule_id)
    return combine(findings, inconclusive)


def audit_text(
    sql_text: str,
    max_chars: int = DEFAULT_MAX_QUERY_CHARS,
    rules: Sequence[AuditRule] | None = None,
) -> AuditResult:
    """Validate then audit raw SQL text. Never raises."""
    return audit_validated(validate_sql(sql_text, max_chars), rules)
