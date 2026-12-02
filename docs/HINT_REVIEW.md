# Hint wording review

The project owner reviewed all 18 hints in `backend/app/assistance/catalogue.py` on **December 2, 2026**. That covers both phases (investigation and transfer), all six stages and all three tiers. The approved wording is in the catalogue.

## Requirement 9.13

No hint may contain the Reconciliation, the Discrepancy, any specific monetary figure, or completed SQL.

## Checklist

- [x] Read every hint for every phase (investigation, transfer), stage and tier (1 nudge, 2 direction, 3 near-explicit).
- [x] No hint states or implies the reconciled net sales figure, the discrepancy, a corrected monetary figure or any dollar or cent amount.
- [x] No hint contains a complete, runnable query or completed SQL.
- [x] Tier 3 hints are near-explicit but still leave the learner to do the work. None gives a completed solution.
- [x] Transfer-phase hints do not reveal per-segment answers or values.
- [x] Tone is neutral, with no correctness verdicts on the learner's work.
- [x] The catalogue guard tests pass after the edits (`cd backend && .venv/bin/python -m pytest tests/test_hints_unit.py tests/integration/test_hint_service.py tests/integration/test_api_hints.py`).

## Wording revisions

The review changed three hints. The other 15 were approved as drafted.

| Hint | Approved wording |
|---|---|
| `investigation.investigate.t2` | Compare the number of joined rows with the number of distinct orders and refunds. Think about whether grouping records at their natural level before combining tables could help you understand the difference. |
| `investigation.investigate.t3` | A likely culprit is a join that repeats records. Investigate whether the same refund appears more than once after joining refunds to order items. Compare the refund totals before and after the join, and identify which relationship changes the number of contributing rows. |
| `investigation.report.t3` | Revisit the grain of each measure in your investigation. Trace an order and its refunds through the joins you used, then check whether the records contributing to each aggregate still represent the business records you intended to count. |

## Ongoing guard

`backend/tests/test_hints_unit.py` checks every entry for digits, currency symbols, the words "reconciliation" and "discrepancy", and SQL patterns. It also checks that Tier 1 and 2 hints don't state the root cause outright. Any future wording change needs the same human review; the guard is not a substitute for it.
