"""End-to-end Auditor fixtures: realistic learner queries through audit_text with the
full rule registry (R1 to R5 active together).

Each row of FIXTURES states the full expected outcome: outcome, the set of rule ids
that produced findings and the set of rule ids reported inconclusive.

Requirements: 7.2, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.13, 14.1
"""

from __future__ import annotations

import pytest
from app.audit import NO_FINDINGS_NOTICE, AuditOutcome, audit_text
from app.audit.registry import get_rules
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL

F, N, I, U = (
    AuditOutcome.FINDINGS,
    AuditOutcome.NO_FINDINGS,
    AuditOutcome.INCONCLUSIVE,
    AuditOutcome.UNSUPPORTED,
)

_ITEM_NET = "oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)"

FIXTURES: list[tuple[str, str, AuditOutcome, set[str], set[str]]] = [
    # ---- the two Case queries ------------------------------------------------
    # Dashboard_Logic: refunds are aggregated after joining order_items (fan-out).
    # Same eligibility filters and COALESCE as the reference, so only R1 fires.
    ("dashboard_logic", DASHBOARD_LOGIC_SQL, F, {"R1"}, set()),
    ("reference_sql", REFERENCE_NET_SALES_SQL, N, set(), set()),
    # ---- correct learner queries ----------------------------------------------
    (
        "correct_net_sales_separate_scopes",
        f"""
        WITH gross AS (
            SELECT COALESCE(SUM({_ITEM_NET}), 0) AS g
            FROM case_data.order_items oi
            WHERE oi.order_id IN (SELECT order_id FROM case_data.orders WHERE status = 'Completed')
        ), refunded AS (
            SELECT COALESCE(SUM(r.amount_minor_units), 0) AS t
            FROM case_data.refunds r
            WHERE r.status = 'Completed'
              AND r.order_id IN (SELECT order_id FROM case_data.orders WHERE status = 'Completed')
        )
        SELECT gross.g - refunded.t FROM gross CROSS JOIN refunded
        """,
        N, set(), set(),
    ),
    (
        "gross_sales_with_coalesce",
        f"""SELECT SUM({_ITEM_NET}) FROM case_data.order_items oi
            JOIN case_data.orders o ON o.order_id = oi.order_id
            WHERE o.status = 'Completed'""",
        N, set(), set(),
    ),
    (
        "refund_total_case_conditional_aggregation",
        """SELECT SUM(CASE WHEN r.status = 'Completed' THEN r.amount_minor_units ELSE 0 END)
           FROM case_data.refunds r JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed'""",
        N, set(), set(),
    ),
    (
        "per_order_refunds_left_join_filter_in_on",
        """SELECT o.order_id, SUM(r.amount_minor_units)
           FROM case_data.orders o
           LEFT JOIN case_data.refunds r ON r.order_id = o.order_id AND r.status = 'Completed'
           WHERE o.status = 'Completed' GROUP BY o.order_id""",
        N, set(), set(),
    ),
    (
        "count_distinct_owner_key_after_join",
        """SELECT COUNT(DISTINCT o.order_id)
           FROM case_data.orders o JOIN case_data.order_items oi ON oi.order_id = o.order_id
           WHERE o.status = 'Completed'""",
        N, set(), set(),
    ),
    ("non_monetary_browse", "SELECT * FROM case_data.orders LIMIT 5", N, set(), set()),
    ("plain_count", "SELECT COUNT(*) FROM case_data.orders", N, set(), set()),
    # ---- R1 fan-out ------------------------------------------------------------
    (
        "r1_naive_join_of_items_and_refunds",
        f"""SELECT SUM({_ITEM_NET}) - SUM(r.amount_minor_units)
            FROM case_data.orders o
            JOIN case_data.order_items oi ON oi.order_id = o.order_id
            JOIN case_data.refunds r ON r.order_id = o.order_id
            WHERE o.status = 'Completed' AND r.status = 'Completed'""",
        F, {"R1", "R5"}, set(),
    ),
    (
        "r1_group_by_refund_id_does_not_repair_fan_out",
        """SELECT r.refund_id, SUM(r.amount_minor_units)
           FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           JOIN case_data.order_items oi ON oi.order_id = o.order_id
           WHERE o.status = 'Completed' AND r.status = 'Completed'
           GROUP BY r.refund_id""",
        F, {"R1"}, set(),
    ),
    (
        "r1_count_star_over_one_to_many",
        """SELECT COUNT(*) FROM case_data.orders o
           JOIN case_data.order_items oi ON oi.order_id = o.order_id""",
        F, {"R1"}, set(),
    ),
    (
        # refunds pre-aggregated per order, then joined to order_items: still fans out.
        # The CTE is per-order and its consumer joins it to Completed orders, so R3 is satisfied.
        "r1_pre_aggregated_then_joined_to_items",
        """WITH rt AS (
               SELECT order_id, SUM(amount_minor_units) AS rs
               FROM case_data.refunds WHERE status = 'Completed' GROUP BY order_id)
           SELECT SUM(rt.rs) FROM rt
           JOIN case_data.order_items oi ON oi.order_id = rt.order_id
           JOIN case_data.orders o ON o.order_id = oi.order_id
           WHERE o.status = 'Completed'""",
        F, {"R1"}, set(),
    ),
    # ---- R2 refund status -------------------------------------------------------
    (
        "r2_no_refund_status_filter",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.order_id IN (SELECT order_id FROM case_data.orders WHERE status = 'Completed')""",
        F, {"R2"}, set(),
    ),
    (
        "r2_order_status_used_where_refund_status_needed",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed'""",
        F, {"R2"}, set(),
    ),
    (
        "r2_in_list_admits_pending",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed' AND r.status IN ('Completed', 'Pending')""",
        F, {"R2"}, set(),
    ),
    (
        "r2_unresolvable_or_predicate",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed' AND (r.status = 'Completed' OR r.status = 'Pending')""",
        I, set(), {"R2"},
    ),
    (
        "r2_unresolvable_function_on_status",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed' AND LOWER(r.status) = 'completed'""",
        I, set(), {"R2"},
    ),
    # ---- R3 order status ----------------------------------------------------------
    (
        "r3_refunds_without_order_status",
        "SELECT SUM(r.amount_minor_units) FROM case_data.refunds r WHERE r.status = 'Completed'",
        F, {"R3"}, set(),
    ),
    (
        "r3_not_equal_cancelled_admits_other_statuses",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status <> 'Cancelled' AND r.status = 'Completed'""",
        F, {"R3"}, set(),
    ),
    (
        "r3_items_without_any_order_status",
        f"SELECT SUM({_ITEM_NET}) FROM case_data.order_items oi",
        F, {"R3"}, set(),
    ),
    # ---- R2 and R3 together -------------------------------------------------------
    (
        "r2_r3_unfiltered_refund_total",
        "SELECT SUM(amount_minor_units) FROM case_data.refunds",
        F, {"R2", "R3"}, set(),
    ),
    # ---- R4 NULL-sensitive discount -------------------------------------------------
    (
        "r4_discount_without_coalesce",
        """SELECT SUM(oi.quantity * oi.unit_price_minor_units - oi.discount_minor_units)
           FROM case_data.order_items oi
           WHERE oi.order_id IN (SELECT order_id FROM case_data.orders WHERE status = 'Completed')""",
        F, {"R4"}, set(),
    ),
    # ---- R5 inner join drops orderless rows -----------------------------------------
    (
        "r5_inner_join_refunds_per_order",
        """SELECT o.order_id, SUM(r.amount_minor_units)
           FROM case_data.orders o JOIN case_data.refunds r ON r.order_id = o.order_id
           WHERE o.status = 'Completed' AND r.status = 'Completed'
           GROUP BY o.order_id""",
        F, {"R5"}, set(),
    ),
    (
        "r5_inner_join_refunds_per_segment",
        """SELECT c.customer_segment, SUM(r.amount_minor_units)
           FROM case_data.customers c
           JOIN case_data.orders o ON o.customer_id = c.customer_id
           JOIN case_data.refunds r ON r.order_id = o.order_id
           WHERE o.status = 'Completed' AND r.status = 'Completed'
           GROUP BY c.customer_segment""",
        F, {"R5"}, set(),
    ),
    # ---- approved auditor fixes (checkpoint 5) ---------------------------------------
    # Fix 1: a status predicate in a LEFT JOIN ON does not filter the preserved-side measure.
    (
        "fix1_left_join_on_orders_status_does_not_satisfy_r3",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           LEFT JOIN case_data.orders o ON o.order_id = r.order_id AND o.status = 'Completed'
           WHERE r.status = 'Completed'""",
        F, {"R3"}, set(),
    ),
    (
        "fix1_left_join_on_status_of_measure_owner_still_satisfies_r2",
        """SELECT o.order_id, SUM(r.amount_minor_units) FROM case_data.orders o
           LEFT JOIN case_data.refunds r ON r.order_id = o.order_id AND r.status = 'Completed'
           WHERE o.status = 'Completed' GROUP BY o.order_id""",
        N, set(), set(),
    ),
    # Fix 2: order status enforced where a per-order CTE is consumed.
    (
        "fix2_cte_per_order_refunds_consumed_via_inner_join_to_completed_orders",
        """WITH rt AS (SELECT r.order_id, SUM(r.amount_minor_units) AS t
                        FROM case_data.refunds r WHERE r.status = 'Completed' GROUP BY r.order_id)
           SELECT o.customer_id, rt.t FROM case_data.orders o
           JOIN rt ON rt.order_id = o.order_id WHERE o.status = 'Completed'""",
        N, set(), set(),
    ),
    (
        "fix2_cte_per_order_refunds_consumed_via_semi_join",
        """WITH rt AS (SELECT r.order_id, SUM(r.amount_minor_units) AS t
                        FROM case_data.refunds r WHERE r.status = 'Completed' GROUP BY r.order_id)
           SELECT rt.order_id, rt.t FROM rt
           WHERE rt.order_id IN (SELECT order_id FROM case_data.orders WHERE status = 'Completed')""",
        N, set(), set(),
    ),
    (
        "fix2_negative_consumer_has_no_order_filter",
        """WITH rt AS (SELECT r.order_id, SUM(r.amount_minor_units) AS t
                        FROM case_data.refunds r WHERE r.status = 'Completed' GROUP BY r.order_id)
           SELECT o.customer_id, rt.t FROM case_data.orders o JOIN rt ON rt.order_id = o.order_id""",
        F, {"R3"}, set(),
    ),
    (
        "fix2_negative_cte_not_grouped_by_order_id",
        """WITH rt AS (SELECT r.status AS st, SUM(r.amount_minor_units) AS t
                        FROM case_data.refunds r WHERE r.status = 'Completed' GROUP BY r.status)
           SELECT o.order_id, rt.t FROM case_data.orders o
           JOIN rt ON rt.st = o.status WHERE o.status = 'Completed'""",
        F, {"R3"}, set(),
    ),
    (
        "fix2_negative_consumer_joins_on_other_key",
        """WITH rt AS (SELECT r.order_id, SUM(r.amount_minor_units) AS t
                        FROM case_data.refunds r WHERE r.status = 'Completed' GROUP BY r.order_id)
           SELECT rt.t FROM rt, case_data.orders o WHERE o.status = 'Completed'""",
        F, {"R3"}, set(),
    ),
    # Fix 3: correlated EXISTS / IN are semi-joins.
    (
        "fix3_correlated_exists_completed_orders_satisfies_r3",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND EXISTS (SELECT 1 FROM case_data.orders o
                         WHERE o.order_id = r.order_id AND o.status = 'Completed')""",
        N, set(), set(),
    ),
    (
        "fix3_correlated_in_completed_orders",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND r.order_id IN (SELECT o.order_id FROM case_data.orders o
                                WHERE o.status = 'Completed' AND o.order_id = r.order_id)""",
        N, set(), set(),
    ),
    (
        "fix3_exists_with_other_status_is_a_finding_not_inconclusive",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND EXISTS (SELECT 1 FROM case_data.orders o
                         WHERE o.order_id = r.order_id AND o.status <> 'Cancelled')""",
        F, {"R3"}, set(),
    ),
    (
        "fix3_exists_not_correlated_on_order_id_is_a_finding",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND EXISTS (SELECT 1 FROM case_data.orders o
                         WHERE o.customer_id = r.refund_id AND o.status = 'Completed')""",
        F, {"R3"}, set(),
    ),
    (
        "fix3_or_connected_exists_does_not_satisfy_r3",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND (EXISTS (SELECT 1 FROM case_data.orders o
                          WHERE o.order_id = r.order_id AND o.status = 'Completed')
                  OR r.amount_minor_units > 0)""",
        F, {"R3"}, set(),
    ),
    (
        "fix3_not_exists_does_not_satisfy_r3",
        """SELECT SUM(r.amount_minor_units) FROM case_data.refunds r
           WHERE r.status = 'Completed'
             AND NOT EXISTS (SELECT 1 FROM case_data.orders o
                             WHERE o.order_id = r.order_id AND o.status = 'Completed')""",
        F, {"R3"}, set(),
    ),
    (
        "fix3_correlated_exists_does_not_make_r1_inconclusive",
        """SELECT COUNT(*) FROM case_data.orders o
           WHERE EXISTS (SELECT 1 FROM case_data.refunds r WHERE r.order_id = o.order_id)""",
        N, set(), set(),
    ),
    (
        "fix3_scalar_correlated_subquery_stays_inconclusive_for_r1",
        """SELECT SUM(o.order_id + (SELECT COUNT(*) FROM case_data.refunds r WHERE r.order_id = o.order_id))
           FROM case_data.orders o""",
        I, set(), {"R1"},
    ),
    # ---- Inconclusive and precedence ----------------------------------------------------
    (
        "inconclusive_sum_distinct_r1",
        """SELECT SUM(DISTINCT r.amount_minor_units) FROM case_data.refunds r
           JOIN case_data.orders o ON o.order_id = r.order_id
           WHERE o.status = 'Completed' AND r.status = 'Completed'""",
        I, set(), {"R1"},
    ),
    (
        "inconclusive_window_function_with_findings_listed_alongside",
        """SELECT order_id, SUM(amount_minor_units) OVER (PARTITION BY order_id)
           FROM case_data.refunds""",
        F, {"R2", "R3"}, {"R1"},
    ),
    (
        "findings_take_precedence_over_inconclusive",
        """SELECT SUM(DISTINCT r.amount_minor_units), SUM(r.amount_minor_units)
           FROM case_data.refunds r""",
        F, {"R2", "R3"}, {"R1"},
    ),
]


@pytest.mark.parametrize(
    "sql,outcome,matched,inconclusive",
    [pytest.param(s, o, m, i, id=name) for name, s, o, m, i in FIXTURES],
)
def test_fixture_full_outcome(sql, outcome, matched, inconclusive):
    result = audit_text(sql)
    assert result.outcome is outcome
    assert {f.rule_id for f in result.findings} == matched
    assert set(result.inconclusive_rules) == inconclusive
    assert result.unsupported_reason is None
    if outcome is N:
        assert result.notice == NO_FINDINGS_NOTICE
    else:
        assert result.notice is None


def test_all_five_rules_are_registered_together():
    assert {str(r.rule_id) for r in get_rules()} == {"R1", "R2", "R3", "R4", "R5"}


# ---------------------------------------------------------------- Dashboard_Logic / reference


def test_dashboard_logic_yields_r1_in_the_refund_scope_only():
    result = audit_text(DASHBOARD_LOGIC_SQL)
    assert [f.rule_id for f in result.findings] == ["R1"]
    assert "amount_minor_units" in result.findings[0].matched_part
    assert result.inconclusive_rules == ()


def test_reference_sql_yields_no_r1_or_any_finding():
    result = audit_text(REFERENCE_NET_SALES_SQL)
    assert result.outcome is AuditOutcome.NO_FINDINGS
    assert result.findings == ()


# ---------------------------------------------------------------- notice and Unsupported


def test_no_findings_notice_states_it_is_not_a_proof_of_correctness():
    result = audit_text(REFERENCE_NET_SALES_SQL)
    assert result.notice == NO_FINDINGS_NOTICE
    assert "does not prove" in result.notice


@pytest.mark.parametrize(
    "sql,reason",
    [
        ("SELEC FROM", "the query cannot be parsed"),
        ("SELECT 1; SELECT 2", "multiple_statements"),
        ("DELETE FROM case_data.orders", "data_modification"),
        ("SELECT * FROM pg_catalog.pg_user", "non_case_data_access"),
        ("SELECT * FROM information_schema.tables", "non_case_data_access"),
    ],
)
def test_unsupported_for_unparseable_and_out_of_scope(sql, reason):
    result = audit_text(sql)
    assert result.outcome is AuditOutcome.UNSUPPORTED
    assert result.unsupported_reason == reason
    assert result.findings == () and result.inconclusive_rules == ()
    assert result.notice is None


def test_unsupported_for_over_length_text_even_if_otherwise_findable():
    sql = "SELECT SUM(amount_minor_units) FROM case_data.refunds"
    assert audit_text(sql).outcome is AuditOutcome.FINDINGS
    result = audit_text(sql, max_chars=len(sql) - 1)
    assert result.outcome is AuditOutcome.UNSUPPORTED
    assert result.unsupported_reason == "query text exceeds the maximum length"
    assert result.findings == ()


# ---------------------------------------------------------------- determinism


@pytest.mark.parametrize("name,sql", [(n, s) for n, s, *_ in FIXTURES])
def test_auditing_is_deterministic_on_repeated_input(name, sql):
    assert audit_text(sql) == audit_text(sql) == audit_text(sql)
