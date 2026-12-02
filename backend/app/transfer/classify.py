"""Pure Transfer_Challenge classification (Requirements 11.4, 11.6, 11.7, 11.8).

Order: execution outcome -> structure -> exact integer comparison. Column aliases and row
order are ignored: field 1 is the segment, field 2 the net revenue, by position. Mismatch
results carry segment NAMES only, never correct values (11.8).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

SEGMENTS = ("Consumer", "Business", "Wholesale")

REJECTED = "rejected"
RATE_LIMITED = "rate_limited"
EXECUTION_ERROR = "execution_error"
TIMEOUT = "timeout"
STRUCTURAL_MISMATCH = "structural_mismatch"
VALUE_MISMATCH = "value_mismatch"
MATCHED = "matched"
OUTCOMES = (REJECTED, RATE_LIMITED, EXECUTION_ERROR, TIMEOUT,
            STRUCTURAL_MISMATCH, VALUE_MISMATCH, MATCHED)

_EXEC_MAP = {"rejected": REJECTED, "rate_limited": RATE_LIMITED,
             "error": EXECUTION_ERROR, "timeout": TIMEOUT}

_NAME_MAX = 40


class _ExecutionLike(Protocol):
    outcome: str
    columns: list[str] | None
    rows: list[tuple] | None
    truncated: bool


@dataclass(frozen=True)
class TransferClassification:
    outcome: str
    structural_issues: tuple[str, ...] = ()       # e.g. "missing_segment:Business"
    differing_segments: tuple[str, ...] = ()      # names only

    @property
    def structural_issue(self) -> str | None:
        return ",".join(self.structural_issues) if self.structural_issues else None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal) and value.is_finite() and value == value.to_integral_value():
        return int(value)
    return None


def _label(value: Any) -> str:
    return str(value)[:_NAME_MAX]


def classify_transfer(execution: _ExecutionLike,
                      reference: dict[str, int]) -> TransferClassification:
    if execution.outcome != "success":
        return TransferClassification(_EXEC_MAP.get(execution.outcome, EXECUTION_ERROR))

    if execution.truncated:
        return TransferClassification(STRUCTURAL_MISMATCH, ("too_many_rows",))

    rows = [tuple(r) for r in (execution.rows or [])]
    columns = execution.columns or []
    if len(columns) != 2 or any(len(r) != 2 for r in rows):
        return TransferClassification(STRUCTURAL_MISMATCH, ("wrong_field_count",))

    issues: list[str] = []
    values: dict[str, int] = {}
    seen: Counter[str] = Counter()
    bad_value = False
    for seg, val in rows:
        if not isinstance(seg, str):
            issues.append("invalid_segment_value")
            continue
        seen[seg] += 1
        if seg in SEGMENTS:
            n = _as_int(val)
            if n is None:
                bad_value = True
            else:
                values[seg] = n
        elif not isinstance(val, (int, Decimal)) or _as_int(val) is None:
            bad_value = True
    if bad_value:
        issues.append("non_integer_value")
    for seg in SEGMENTS:
        if seen[seg] == 0:
            issues.append(f"missing_segment:{seg}")
        elif seen[seg] > 1:
            issues.append(f"duplicate_segment:{seg}")
    for seg in sorted(s for s in seen if s not in SEGMENTS):
        issues.append(f"extra_segment:{_label(seg)}")
    # dedupe, keep order
    issues = list(dict.fromkeys(issues))
    if issues:
        return TransferClassification(STRUCTURAL_MISMATCH, tuple(issues))

    differing = tuple(s for s in SEGMENTS if values.get(s) != reference.get(s))
    if differing:
        return TransferClassification(VALUE_MISMATCH, differing_segments=differing)
    return TransferClassification(MATCHED)
