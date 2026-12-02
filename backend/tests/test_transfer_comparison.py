"""Transfer comparison tests (task 17.2, pure part).

Requirements: 11.4, 11.5, 11.6, 11.7, 11.8, 11.11, 11.13.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from decimal import Decimal

import pytest

from app.transfer.classify import (
    OUTCOMES, SEGMENTS, classify_transfer,
)

REF = {"Consumer": 123_457, "Business": 9_876_543, "Wholesale": 55_500_001}
GOOD = [(s, REF[s]) for s in SEGMENTS]


@dataclass
class Ex:
    outcome: str = "success"
    columns: list[str] | None = None
    rows: list[tuple] | None = None
    truncated: bool = False


def ok(rows, columns=("segment", "net")):
    return Ex(columns=list(columns), rows=list(rows))


@pytest.mark.parametrize("seg", SEGMENTS)
@pytest.mark.parametrize("delta", [-1, 1])
def test_one_cent_off_in_any_segment_mismatches(seg, delta):
    rows = [(s, REF[s] + (delta if s == seg else 0)) for s in SEGMENTS]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "value_mismatch" and r.differing_segments == (seg,)


@pytest.mark.parametrize("perm", list(itertools.permutations(GOOD)))
@pytest.mark.parametrize("cols", [("a", "b"), ("net", "segment"), ("x", "x")])
def test_order_and_alias_independent(perm, cols):
    assert classify_transfer(ok(perm, cols), REF).outcome == "matched"


def test_all_segments_wrong_names_all_segments():
    rows = [(s, REF[s] + 5) for s in SEGMENTS]
    assert classify_transfer(ok(rows), REF).differing_segments == SEGMENTS


def test_structural_issues_named():
    r = classify_transfer(ok([("Consumer", 1)]), REF)
    assert set(r.structural_issues) == {"missing_segment:Business", "missing_segment:Wholesale"}
    r = classify_transfer(ok(GOOD + [("Business", REF["Business"])]), REF)
    assert r.structural_issues == ("duplicate_segment:Business",)
    r = classify_transfer(ok(GOOD + [("Retail", 1)]), REF)
    assert r.structural_issues == ("extra_segment:Retail",)
    assert classify_transfer(ok(GOOD, ("a", "b", "c")), REF).structural_issues == ("wrong_field_count",)
    assert classify_transfer(Ex(columns=["a", "b"], rows=[("Consumer", 1, 2)]), REF
                             ).structural_issues == ("wrong_field_count",)


@pytest.mark.parametrize("bad", [1.5, float(REF["Consumer"]), Decimal("1.5"), "123457", None, True])
def test_non_integer_values_structural(bad):
    rows = [("Consumer", bad)] + GOOD[1:]
    r = classify_transfer(ok(rows), REF)
    assert r.outcome == "structural_mismatch" and "non_integer_value" in r.structural_issues


def test_more_than_500_rows_is_structural_even_if_prefix_correct():
    r = classify_transfer(Ex(columns=["a", "b"], rows=GOOD + [("Consumer", 1)] * 497, truncated=True), REF)
    assert r.outcome == "structural_mismatch" and r.structural_issues == ("too_many_rows",)


def test_mismatch_never_contains_correct_values():
    rows = [("Consumer", 1), ("Business", 2), ("Wholesale", REF["Wholesale"])]
    r = classify_transfer(ok(rows), REF)
    text = repr(r)
    assert r.differing_segments == ("Consumer", "Business")
    for v in REF.values():
        assert str(v) not in text
    # structural issues also never carry values, even for extra-segment names
    r = classify_transfer(ok(GOOD + [("Retail", REF["Consumer"])]), REF)
    assert all(str(v) not in repr(r) for v in REF.values())


def _all_cases():
    yield Ex(outcome="rejected")
    yield Ex(outcome="rate_limited")
    yield Ex(outcome="error")
    yield Ex(outcome="timeout")
    yield ok([])
    yield ok(GOOD, ("a",))
    yield Ex(columns=["a", "b"], rows=GOOD, truncated=True)
    yield ok([(s, REF[s] + 1) for s in SEGMENTS])
    yield ok(GOOD)


def test_every_case_classified_exactly_once_and_all_outcomes_reachable():
    seen = []
    for ex in _all_cases():
        r = classify_transfer(ex, REF)
        assert r.outcome in OUTCOMES
        assert (r.outcome == "structural_mismatch") == bool(r.structural_issues)
        assert (r.outcome == "value_mismatch") == bool(r.differing_segments)
        assert not (r.structural_issues and r.differing_segments)
        seen.append(r.outcome)
    assert set(seen) == set(OUTCOMES)
