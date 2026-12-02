"""Property 2: Dashboard_Logic and reference SQL agree with the Python computations.

**Validates: Requirements 3.3, 3.7, 3.9, 3.11**
"""
from __future__ import annotations

import pytest

from app.case.check import DASHBOARD_COMPONENTS_SQL, REFERENCE_COMPONENTS_SQL
from app.case.generator import generate_dataset
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.case.reference import dashboard_model, reference_computation
from app.case.seed import seed_if_empty
from app.case.snapshot import CaseSnapshot


@pytest.fixture(scope="module")
def seeded(lab_db):
    seed_if_empty(lab_db.url("lab_migrator"))  # idempotent; seeds once per database
    return lab_db


@pytest.fixture(scope="module")
def snapshot():
    return CaseSnapshot.from_rows(generate_dataset())


def _one(db, role, sql):
    with db.connect(role) as conn:
        return conn.execute(sql).fetchone()


@pytest.mark.parametrize("role", ["lab_reference_ro", "lab_learner_ro"])
def test_dashboard_logic_equals_python_dashboard_figure(seeded, snapshot, role):
    (net,) = _one(seeded, role, DASHBOARD_LOGIC_SQL)
    assert net == dashboard_model(snapshot)


@pytest.mark.parametrize("role", ["lab_reference_ro", "lab_learner_ro"])
def test_reference_sql_equals_python_reference_net_sales(seeded, snapshot, role):
    (net,) = _one(seeded, role, REFERENCE_NET_SALES_SQL)
    assert net == reference_computation(snapshot).net_sales_minor_units


@pytest.mark.parametrize("role", ["lab_reference_ro", "lab_learner_ro"])
def test_gross_components_equal_python_gross_sales(seeded, snapshot, role):
    expected = reference_computation(snapshot).gross_minor_units
    dash_gross, _ = _one(seeded, role, DASHBOARD_COMPONENTS_SQL)
    ref_gross, ref_refunds = _one(seeded, role, REFERENCE_COMPONENTS_SQL)
    assert dash_gross == expected
    assert ref_gross == expected
    assert ref_refunds == reference_computation(snapshot).refund_total_minor_units


def test_two_queries_differ_by_python_discrepancy(seeded, snapshot):
    (dash,) = _one(seeded, "lab_reference_ro", DASHBOARD_LOGIC_SQL)
    (ref,) = _one(seeded, "lab_reference_ro", REFERENCE_NET_SALES_SQL)
    assert ref != dash
    assert ref - dash == reference_computation(snapshot).net_sales_minor_units - dashboard_model(snapshot)
