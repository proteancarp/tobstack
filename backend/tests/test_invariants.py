from dataclasses import replace
from uuid import uuid4

import pytest

from app.case.generator import generate_dataset
from app.case.invariants import (
    CaseInvariantError,
    assert_invariants,
    check_invariants,
    sql_results_from_model,
)
from app.case.reveal import (
    FiguresNotLoadedError,
    MatchedReportProof,
    RevealedFigures,
    clear_figures,
    load_figures,
    reveal_figures,
)
from app.case.snapshot import CaseSnapshot


@pytest.fixture
def snap():
    return CaseSnapshot.from_rows(generate_dataset())


def test_generated_dataset_satisfies_all_invariants(snap):
    assert check_invariants(snap, sql_results_from_model(snap)) == []


def test_order_without_item_is_reported(snap):
    victim = snap.order_items[0].order_id
    broken = replace(snap, order_items=tuple(i for i in snap.order_items if i.order_id != victim))
    assert any("without an order item" in m for m in check_invariants(broken, sql_results_from_model(broken)))


def test_sql_mismatches_are_reported(snap):
    ok = sql_results_from_model(snap)
    msgs = check_invariants(snap, replace(ok, reference_net=ok.reference_net + 1,
                                          dashboard_gross=ok.dashboard_gross + 1))
    assert any("reference SQL net" in m for m in msgs)
    assert any("Dashboard_Logic gross" in m for m in msgs)
    with pytest.raises(CaseInvariantError):
        assert_invariants(snap, replace(ok, dashboard_net=ok.dashboard_net + 1))


def test_no_null_discounts_is_reported(snap):
    no_null = replace(snap, order_items=tuple(
        replace(i, discount_minor_units=i.discount_minor_units or 0) for i in snap.order_items))
    assert any("no NULL discounts" in m for m in check_invariants(no_null, sql_results_from_model(no_null)))


def test_missing_affected_order_in_segment_is_reported(snap):
    cust_seg = {c.customer_id: c.customer_segment for c in snap.customers}
    drop = {o.order_id for o in snap.orders if cust_seg[o.customer_id] == "Wholesale"}
    broken = replace(
        snap,
        orders=tuple(o for o in snap.orders if o.order_id not in drop),
        order_items=tuple(i for i in snap.order_items if i.order_id not in drop),
        refunds=tuple(r for r in snap.refunds if r.order_id not in drop))
    assert any("Wholesale" in m for m in check_invariants(broken, sql_results_from_model(broken)))


# ---- reveal gating ----------------------------------------------------------
def test_reveal_requires_matched_proof():
    clear_figures()
    with pytest.raises(PermissionError):
        MatchedReportProof.from_matched_report(session_id=uuid4(), report_submission_id=uuid4(),
                                               outcome="figure_mismatch")
    with pytest.raises(TypeError):
        MatchedReportProof(_token=object(), session_id=uuid4(), report_submission_id=uuid4())
    with pytest.raises(PermissionError):
        reveal_figures(None)  # type: ignore[arg-type]

    proof = MatchedReportProof.from_matched_report(
        session_id=uuid4(), report_submission_id=uuid4(), outcome="matched")
    with pytest.raises(FiguresNotLoadedError):
        reveal_figures(proof)
    load_figures(RevealedFigures(100, 7))
    try:
        assert reveal_figures(proof) == RevealedFigures(100, 7)
    finally:
        clear_figures()
