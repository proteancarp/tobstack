"""Unit tests for the pure classify_transfer (task 17.1; full suite is 17.2)."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.transfer.classify import classify_transfer

REF = {"Consumer": 1000, "Business": 2000, "Wholesale": 3000}


@dataclass
class Ex:
    outcome: str = "success"
    columns: list[str] | None = None
    rows: list[tuple] | None = None
    truncated: bool = False


def ok(rows, columns=("a", "b")):
    return Ex(columns=list(columns), rows=rows)


GOOD = [("Consumer", 1000), ("Business", 2000), ("Wholesale", 3000)]


def test_matches_regardless_of_order_and_alias():
    r = classify_transfer(ok(list(reversed(GOOD)), ("x", "y")), REF)
    assert r.outcome == "matched"


def test_decimal_integral_accepted():
    rows = [(s, Decimal(v)) for s, v in GOOD]
    assert classify_transfer(ok(rows), REF).outcome == "matched"


def test_one_cent_off_is_value_mismatch_naming_segment_only():
    rows = [("Consumer", 1001), ("Business", 2000), ("Wholesale", 3000)]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "value_mismatch"
    assert r.differing_segments == ("Consumer",)
    assert r.structural_issues == ()


@pytest.mark.parametrize("outcome,expected", [
    ("rejected", "rejected"), ("rate_limited", "rate_limited"),
    ("error", "execution_error"), ("timeout", "timeout")])
def test_non_success_outcomes(outcome, expected):
    assert classify_transfer(Ex(outcome=outcome), REF).outcome == expected


def test_truncated_is_too_many_rows():
    r = classify_transfer(Ex(columns=["a", "b"], rows=GOOD, truncated=True), REF)
    assert r.outcome == "structural_mismatch" and r.structural_issues == ("too_many_rows",)


def test_wrong_field_count():
    r = classify_transfer(Ex(columns=["a"], rows=[("Consumer",)]), REF)
    assert r.outcome == "structural_mismatch" and r.structural_issues == ("wrong_field_count",)


def test_missing_duplicate_extra_named():
    rows = [("Consumer", 1000), ("Consumer", 1000), ("Business", 2000), ("Other", 5)]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "structural_mismatch"
    assert set(r.structural_issues) == {
        "duplicate_segment:Consumer", "missing_segment:Wholesale", "extra_segment:Other"}


def test_empty_result_missing_all():
    r = classify_transfer(ok([]), REF)
    assert r.outcome == "structural_mismatch"
    assert len(r.structural_issues) == 3


@pytest.mark.parametrize("bad", [1000.0, True, None, Decimal("1000.5"), "1000"])
def test_non_integer_values_structural(bad):
    rows = [("Consumer", bad), ("Business", 2000), ("Wholesale", 3000)]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "structural_mismatch" and "non_integer_value" in r.structural_issues


def test_non_string_segment_structural():
    rows = [(1, 1000), ("Business", 2000), ("Wholesale", 3000)]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "structural_mismatch"
    assert "invalid_segment_value" in r.structural_issues
