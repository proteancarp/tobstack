"""Unit tests: AI response validator, scripted fallbacks and picker (task 14.3).

**Validates: Requirements 8.10, 8.11, 8.15, 8.16, 8.20**
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from app.execution.repository import StoredExecutionRecord
from app.prosecutor.context import build_context
from app.prosecutor.fallback import DISTRACTOR_PROBES, TEMPLATES, pick_fallback
from app.prosecutor.validation import ChallengeResponse, Rejection, validate_challenge

SESSION = uuid4()
RECON, DISC = 123456, 4321


def node(confidence="High"):
    from app.reasoning.models import ReasoningNode
    return ReasoningNode(uuid4(), SESSION, "hypothesis", "Refunds are wrong", "why",
                         confidence, "Open", datetime.now(UTC))


def rec(query="SELECT order_id FROM case_data.orders", outcome="success", findings=None,
        rows=None):
    rows = rows if rows is not None else [[7, 250]]
    return StoredExecutionRecord(
        id=uuid4(), session_id=SESSION, context="investigation", query_text=query,
        submitted_at=datetime.now(UTC), outcome=outcome, duration_ms=1,
        row_count=len(rows), truncated=False, total_row_count=len(rows), error_message=None,
        columns=["order_id", "amount"], rows=rows,
        audit_outcome="Findings" if findings else "No_Findings", audit_unsupported_reason=None,
        audit_findings=findings or [], audit_inconclusive=[], retry_after_s=None)


R1 = [{"rule_id": "R1", "matched_part": "JOIN order_items", "reason": "fan-out"}]


@pytest.fixture
def ctx():
    return build_context(node(), [rec(findings=R1)])


def resp(question="Which of your results shows each refund only once?", refs=None, **extra):
    d = {"challenge_kind": "evidence_interpretation", "question": question,
         "evidence_refs": [{"type": "execution_record", "id": "E1"}] if refs is None else refs}
    d.update(extra)
    return d


def check(raw, ctx):
    return validate_challenge(raw, ctx, frozenset({RECON, DISC}))


def test_valid_dict_and_json_text_accepted(ctx):
    assert isinstance(check(resp(), ctx), ChallengeResponse)
    ok = check(json.dumps(resp(refs=[{"type": "audit_finding", "id": "F1"},
                                     {"type": "hypothesis", "id": "H1"}])), ctx)
    assert isinstance(ok, ChallengeResponse)
    # numbers present in the learner's own evidence and rule ids are allowed
    assert isinstance(check(resp("Your result shows 250 for order 7 under R1, so why?"), ctx),
                      ChallengeResponse)


@pytest.mark.parametrize("raw,expected", [
    ("not json {", "parse"),
    ("[1, 2]", "parse"),
    (resp(extra_field="x"), "schema"),
    (resp(challenge_kind="verdict"), "schema"),
    (resp(question="Short?"), "schema"),
    (resp(question="x" * 400 + "?"), "schema"),
    (resp(refs=[]), "schema"),
    ({"challenge_kind": "evidence_interpretation", "question": "Why is that so then?"}, "schema"),
    (resp(question="What did your results show about refunds."), "question_form"),
    (resp(question="What did you see?\n\nAnd why is that?"), "question_form"),
    (resp(refs=[{"type": "execution_record", "id": "E9"}]), "evidence_ref"),
    (resp(refs=[{"type": "audit_finding", "id": "F2"}]), "evidence_ref"),       # invented finding
    (resp(refs=[{"type": "audit_finding", "id": "E1"}]), "evidence_ref"),       # wrong type
    (resp("Have you tried SELECT SUM(amount) FROM refunds?"), "sql_content"),
    (resp("What happens if you use `refunds` alone?"), "sql_content"),
    (resp("What changes if you JOIN refunds to orders only?"), "sql_content"),
    (resp("What if you add GROUP BY order_id to that?"), "sql_content"),
    (resp("Did you filter where status = 'Completed' first?"), "sql_content"),
    (resp("Would COALESCE(discount, 0) change anything here?"), "sql_content"),
    (resp("Does your figure match 123456 in the end?"), "forbidden_figure"),
    (resp("Is the gap really $43.21 overall then?"), "forbidden_figure"),
    (resp("Is the gap really 4,321 cents overall?"), "forbidden_figure"),
    (resp("Why would the total be 999 here instead?"), "foreign_figure"),
    (resp("Your conclusion is correct, so what next?"), "verdict"),
    (resp("You're right about refunds, aren't you?"), "verdict"),
    (resp("Is this the wrong query for the question?"), "verdict"),
])
def test_rejection_classes(ctx, raw, expected):
    out = check(raw, ctx)
    assert isinstance(out, Rejection) and out.check == expected, out


def test_forbidden_figure_rejected_even_if_in_learner_evidence():
    c = build_context(node(), [rec(rows=[[1, RECON]])])
    out = check(resp(f"Why does {RECON} appear in your result?"), c)
    assert isinstance(out, Rejection) and out.check == "forbidden_figure"


# ---- scripted fallbacks ------------------------------------------------------
SQL_PATTERNS = [
    re.compile(r"\bselect\b.*\bfrom\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\b(join|group\s+by|insert|update|delete|coalesce|sum|count)\b", re.IGNORECASE),
    re.compile(r"```|`|;"),
]


def _rendered_texts():
    out = []
    for key, tpl in TEMPLATES.items():
        if "{rule_id}" in tpl:
            out += [tpl.format(rule_id=f"R{i}") for i in range(1, 6)]
        elif "{confidence}" in tpl:
            out += [tpl.format(confidence=c) for c in ("low", "medium", "high")]
        elif "{distractor}" in tpl:
            out += [tpl.format(distractor=d) for _i, d, _p in DISTRACTOR_PROBES]
        else:
            out.append(tpl)
    return out


@pytest.mark.parametrize("text", _rendered_texts())
def test_scripted_text_is_safe_question(text):
    assert text.rstrip().endswith("?")
    assert not re.search(r"(?<!R)\d", text), "no figures"
    assert not re.search(r"[$€£]|reconciliation|discrepancy", text, re.IGNORECASE)
    assert not re.search(r"fan-?out|once per|per item|multipl|duplicat|double", text, re.IGNORECASE)
    assert not re.search(r"\b(correct|incorrect|wrong|right)\b", text, re.IGNORECASE)
    for pat in SQL_PATTERNS:
        assert not pat.search(text), pat.pattern
    # every scripted text would also pass the AI validator's own SQL/verdict checks
    c = build_context(node(), [rec()])
    out = validate_challenge(resp(text[:400]), c, frozenset({RECON, DISC}))
    assert isinstance(out, ChallengeResponse) or out.check == "schema", out


def test_picker_priorities_cover_four_required_categories():
    falsified = pick_fallback(build_context(node(), [rec(findings=R1)]), "Falsified")
    assert falsified.challenge_kind == "falsified_not_revised"

    finding = pick_fallback(build_context(node(), [rec(), rec(findings=R1)]), "Supported")
    assert finding.challenge_kind == "audit_finding_unaddressed"
    assert "R1" in finding.text and finding.refs == ("H1", "E2", "F1")

    none = pick_fallback(build_context(node("High"), []), "Open")
    assert none.challenge_kind == "confidence_vs_evidence" and "high" in none.text
    failed = pick_fallback(build_context(node(), [rec(outcome="error", rows=[])]), "Open")
    assert failed.challenge_kind == "confidence_vs_evidence" and failed.refs == ("H1", "E1")

    untested = pick_fallback(build_context(node(), [rec("SELECT 1 FROM case_data.refunds")]),
                             "Open")
    assert untested.challenge_kind == "distractor_untested"
    assert "orders whose status is not Completed" in untested.text


def test_picker_walks_distractors_in_order_and_always_returns():
    q1 = "SELECT status FROM case_data.orders"
    r = pick_fallback(build_context(node(), [rec(q1)]), "Open")
    assert "refunds whose status" in r.text
    every = [
        "SELECT o.status, r.status FROM case_data.orders o, case_data.refunds r",
        "SELECT discount_minor_units FROM case_data.order_items",
        "SELECT count(*) FROM case_data.order_items oi LEFT JOIN case_data.refunds r ON true",
    ]
    r = pick_fallback(build_context(node(), [rec(q) for q in every]), "Open")
    assert r.challenge_kind == "evidence_interpretation" and r.text.endswith("?")


def test_picker_is_deterministic():
    c = build_context(node(), [rec(findings=R1)])
    assert pick_fallback(c, "Open") == pick_fallback(c, "Open")
