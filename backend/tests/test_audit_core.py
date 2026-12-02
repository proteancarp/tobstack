import sqlglot
from app.audit import NO_FINDINGS_NOTICE, AuditOutcome, audit_text
from app.audit.core import AuditFinding, audit_validated, combine
from app.audit.registry import (
    AuditContext,
    RuleResult,
    RuleStatus,
    get_rules,
    inconclusive,
    match,
    override_rules,
)
from app.audit.scope import JoinKind, analyze_query
from app.case.queries import DASHBOARD_LOGIC_SQL, REFERENCE_NET_SALES_SQL
from app.sql.validator import validate_sql
from sqlglot import exp


def analysis(sql: str):
    return analyze_query(sqlglot.parse_one(sql, read="postgres"))


def scope_of(a, cte_name: str):
    for s in a.scopes:
        parent = s.node.parent
        if isinstance(parent, exp.CTE) and parent.alias_or_name == cte_name:
            return s
    raise AssertionError(cte_name)


class StubRule:
    def __init__(self, rule_id, results):
        self.rule_id = rule_id
        self._results = results

    def evaluate(self, ctx: AuditContext):
        return self._results


# ---------------------------------------------------------------- outcomes


def test_no_rules_registered_yields_no_findings_with_notice():
    assert get_rules() == [] or all(hasattr(r, "evaluate") for r in get_rules())
    with override_rules([]):
        r = audit_text("SELECT order_id FROM case_data.orders")
    assert r.outcome is AuditOutcome.NO_FINDINGS
    assert r.notice == NO_FINDINGS_NOTICE
    assert "does not prove" in r.notice
    assert r.findings == () and r.inconclusive_rules == ()


def test_unsupported_for_unparseable_overlength_and_rejected():
    r = audit_text("SELEC FROM")
    assert (r.outcome, r.unsupported_reason) == (AuditOutcome.UNSUPPORTED, "the query cannot be parsed")
    r = audit_text("SELECT 1 " + " " * 50, max_chars=10)
    assert r.unsupported_reason == "query text exceeds the maximum length"
    r = audit_text("DELETE FROM case_data.orders")
    assert r.outcome is AuditOutcome.UNSUPPORTED and r.unsupported_reason == "data_modification"
    r = audit_text("SELECT * FROM pg_catalog.pg_user")
    assert r.unsupported_reason == "non_case_data_access"
    assert r.findings == () and r.notice is None


def test_precedence_findings_over_inconclusive_over_no_findings():
    m = match("RX", "part", "why")
    i = inconclusive("RY", "unsure")
    sql = "SELECT 1"
    with override_rules([StubRule("RX", [m]), StubRule("RY", [i])]):
        r = audit_text(sql)
    assert r.outcome is AuditOutcome.FINDINGS
    assert [f.rule_id for f in r.findings] == ["RX"]
    assert r.inconclusive_rules == ("RY",)
    with override_rules([StubRule("RY", [i])]):
        r = audit_text(sql)
    assert r.outcome is AuditOutcome.INCONCLUSIVE and r.inconclusive_rules == ("RY",)
    assert r.findings == () and r.notice is None
    with override_rules([StubRule("RZ", [])]):
        assert audit_text(sql).outcome is AuditOutcome.NO_FINDINGS


def test_findings_are_stably_ordered_and_deterministic():
    results = [match("R2", "b", "x"), match("R1", "z", "x"), match("R1", "a", "x")]
    with override_rules([StubRule("R2", results[:1]), StubRule("R1", results[1:])]):
        a = audit_text("SELECT 1")
        b = audit_text("SELECT 1")
    assert a == b
    assert [(f.rule_id, f.matched_part) for f in a.findings] == [("R1", "a"), ("R1", "z"), ("R2", "b")]


def test_rule_exception_is_inconclusive_not_crash():
    class Boom:
        rule_id = "R9"

        def evaluate(self, ctx):
            raise RuntimeError("x")

    with override_rules([Boom()]):
        r = audit_validated(validate_sql("SELECT 1"))
    assert r.outcome is AuditOutcome.INCONCLUSIVE and r.inconclusive_rules == ("R9",)


def test_combine_dedupes():
    f = AuditFinding("R1", "p", "r")
    assert combine([f, f], ["R2", "R2"]).findings == (f,)


# ---------------------------------------------------------------- scope analysis


def test_base_relation_keys_and_group_by_keys():
    a = analysis("SELECT order_id, count(*) AS n FROM case_data.refunds GROUP BY order_id")
    s = a.root
    assert s.relations[0].table == "refunds"
    assert s.rowset_keys == frozenset({frozenset({("refunds", "refund_id")})})
    assert s.output_keys == frozenset({frozenset({"order_id"})})


def test_distinct_and_aggregate_without_group():
    a = analysis("SELECT DISTINCT customer_id, status FROM case_data.orders")
    assert a.root.output_keys == frozenset({frozenset({"customer_id", "status"})})
    a = analysis("SELECT sum(amount_minor_units) FROM case_data.refunds")
    assert a.root.is_single_row


def test_plain_select_maps_primary_key_to_output():
    a = analysis("SELECT order_id AS id, status FROM case_data.orders")
    assert a.root.output_keys == frozenset({frozenset({"id"})})
    a = analysis("SELECT status FROM case_data.orders")
    assert a.root.output_keys == frozenset()


def test_join_classification_fk_directions():
    a = analysis(
        "SELECT 1 FROM case_data.order_items oi JOIN case_data.orders o ON o.order_id = oi.order_id"
    )
    j = a.root.joins[0]
    assert j.kind is JoinKind.MANY_TO_ONE and not j.multiplies_left and j.fk_backed
    a = analysis(
        "SELECT 1 FROM case_data.orders o JOIN case_data.order_items oi ON oi.order_id = o.order_id"
    )
    j = a.root.joins[0]
    assert j.kind is JoinKind.ONE_TO_MANY and j.multiplies_left
    a = analysis(
        "SELECT 1 FROM case_data.refunds r JOIN case_data.order_items oi ON oi.order_id = r.order_id"
    )
    assert a.root.joins[0].kind is JoinKind.MANY_TO_MANY
    assert not a.root.joins[0].fk_backed


def test_unknown_joins():
    for on in ("ON oi.order_id > o.order_id", "ON oi.order_id + 1 = o.order_id"):
        a = analysis(f"SELECT 1 FROM case_data.orders o JOIN case_data.order_items oi {on}")
        assert a.root.joins[0].kind is JoinKind.UNKNOWN
    a = analysis("SELECT 1 FROM case_data.orders o, case_data.order_items oi")
    j = a.root.joins[0]
    assert j.kind is JoinKind.UNKNOWN and j.join_type == "CROSS" and j.multiplies_left


def test_left_join_marks_null_supplying():
    a = analysis(
        "SELECT 1 FROM case_data.orders o LEFT JOIN case_data.refunds r ON r.order_id = o.order_id"
    )
    assert a.root.relation("r").null_supplying and not a.root.relation("o").null_supplying
    assert a.root.joins[0].join_type == "LEFT"


def test_derived_table_pre_aggregation_then_join_still_multiplies():
    a = analysis(
        """
        SELECT 1
        FROM case_data.order_items oi
        JOIN (SELECT order_id, sum(amount_minor_units) AS total
              FROM case_data.refunds GROUP BY order_id) x ON x.order_id = oi.order_id
        """
    )
    s = a.root
    x = s.relation("x")
    assert x.kind == "derived" and x.keys == frozenset({frozenset({"order_id"})})
    j = s.joins[0]
    # x is unique on order_id, so oi rows are not multiplied
    assert j.kind is JoinKind.MANY_TO_ONE
    # keys stay at order-item grain
    assert s.rowset_keys == frozenset({frozenset({("oi", "order_item_id")})})
    a = analysis(
        """
        SELECT 1
        FROM (SELECT order_id, sum(amount_minor_units) AS total
              FROM case_data.refunds GROUP BY order_id) x
        JOIN case_data.order_items oi ON oi.order_id = x.order_id
        """
    )
    j = a.root.joins[0]
    assert j.kind is JoinKind.ONE_TO_MANY and j.multiplies_left
    # derived key (x.order_id) is no longer a key of the joined rows
    assert a.root.rowset_keys == frozenset({frozenset({("oi", "order_item_id")})})


def test_cte_resolution_and_columns():
    a = analysis(
        "WITH t AS (SELECT order_id, status FROM case_data.orders) "
        "SELECT t.status FROM t JOIN case_data.refunds r ON r.order_id = t.order_id"
    )
    t = a.root.relation("t")
    assert t.kind == "cte" and t.columns == ("order_id", "status")
    assert t.keys == frozenset({frozenset({"order_id"})})
    assert a.root.joins[0].kind is JoinKind.ONE_TO_MANY


def test_features_and_correlation():
    a = analysis("SELECT sum(x) OVER () FROM (SELECT 1 AS x) s")
    assert "window_function" in a.root.features
    a = analysis("SELECT 1 UNION SELECT 2")
    assert a.root.kind == "set_operation" and "set_operation" in a.root.features
    a = analysis(
        "SELECT o.order_id FROM case_data.orders o WHERE EXISTS "
        "(SELECT 1 FROM case_data.refunds r WHERE r.order_id = o.order_id)"
    )
    # correlated EXISTS / IN are semi-joins: they do not multiply rows
    assert "correlated_subquery" not in a.root.features
    a = analysis(
        "SELECT o.order_id, (SELECT SUM(r.amount_minor_units) FROM case_data.refunds r "
        "WHERE r.order_id = o.order_id) FROM case_data.orders o"
    )
    assert "correlated_subquery" in a.root.features
    a = analysis("SELECT count(DISTINCT amount_minor_units) FROM case_data.refunds")
    assert "distinct_aggregate" in a.root.features


def test_unresolved_alias_is_recorded_not_raised():
    a = analysis("SELECT 1 FROM case_data.orders o JOIN case_data.refunds r ON x.order_id = o.order_id")
    assert a.root.joins[0].kind is JoinKind.UNKNOWN


def test_dashboard_logic_scopes():
    a = analysis(DASHBOARD_LOGIC_SQL)
    gross = scope_of(a, "gross")
    assert [j.kind for j in gross.joins] == [JoinKind.MANY_TO_ONE]
    assert gross.rowset_keys == frozenset({frozenset({("oi", "order_item_id")})})
    assert gross.is_single_row and len(gross.aggregates) >= 1

    fanned = scope_of(a, "fanned_refunds")
    assert [j.kind for j in fanned.joins] == [JoinKind.MANY_TO_ONE, JoinKind.ONE_TO_MANY]
    assert fanned.joins[1].multiplies_left
    assert fanned.rowset_keys == frozenset({frozenset({("r", "refund_id"), ("oi", "order_item_id")})})
    assert fanned.is_single_row

    root = a.root
    assert root.relation("gross").kind == "cte"
    assert root.relation("fanned_refunds").scope.is_single_row
    assert [j.kind for j in root.joins] == [JoinKind.UNKNOWN]
    assert not root.joins[0].multiplies_left  # CROSS JOIN with a single-row relation
    assert a.scopes[-1] is root


def test_reference_sql_scopes():
    a = analysis(REFERENCE_NET_SALES_SQL)
    for name in ("gross", "refunds_total"):
        s = scope_of(a, name)
        assert s.joins == []  # semi-joins only, via IN subqueries
        assert s.is_single_row
        assert len(s.children) == 1
        assert s.children[0].relations[0].table == "orders"
    assert a.root.joins[0].join_type == "CROSS" and not a.root.joins[0].multiplies_left


def test_analysis_is_deterministic():
    def shape(sql):
        a = analysis(sql)
        return [(s.index, s.kind, s.output_keys, s.rowset_keys, [j.kind for j in s.joins]) for s in a.scopes]

    assert shape(DASHBOARD_LOGIC_SQL) == shape(DASHBOARD_LOGIC_SQL)


def test_rule_modules_autodiscovered(tmp_path):
    # rules_* modules in the package are imported by the registry without core edits
    from app.audit import registry

    registry.load_rule_modules()
    assert registry._loaded
    assert isinstance(RuleStatus.MATCH.value, str) and RuleResult
