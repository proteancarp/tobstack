"""Audit rules R4 and R5.

R4 NULL-sensitive use of ``order_items.discount_minor_units``.
    The column is nullable. A finding is raised when a possibly-NULL value is
    used in arithmetic (``qty * price - discount``, also inside an aggregate)
    without ``COALESCE`` or an equivalent CASE guard, because one NULL makes the
    whole expression NULL and SUM silently skips that row.
    Decisions:
      * ``SUM(discount)`` on its own is NOT a finding: aggregates ignore NULLs.
      * ``SUM(discount)`` (or AVG/MIN/MAX) used as an operand of arithmetic IS a
        finding: an all-NULL group yields NULL and poisons the result.
      * ``COALESCE(x, ..)``, a CASE whose condition tests the column, and
        ``IS [NOT] NULL`` / comparison predicates count as NULL handling.
      * Inconclusive: the value reaches arithmetic through a function the rule
        cannot reason about, or the column reference cannot be resolved.

R5 Inner or comma join to refunds in order-level or customer-level totals.
    Orders without refunds disappear from totals when ``refunds`` is reached by
    an INNER JOIN, a comma join, or is the preserved side, in a scope whose
    aggregation is grouped at order or customer level (or counts or sums
    non-refund measures). A LEFT JOIN to refunds, or aggregating refunds in a
    separate scope, is not a finding.
    Inconclusive: grouping columns of such a scope cannot be resolved.

Pure and deterministic.
"""

from __future__ import annotations

from sqlglot import exp

from .registry import (
    AuditContext,
    RuleResult,
    fragment,
    inconclusive,
    match,
    register_rule,
)
from .schema import NULLABLE_COLUMNS
from .scope import Scope, _own_nodes

_NULLABLE_NAMES = frozenset(c for _, c in NULLABLE_COLUMNS)

_ARITHMETIC = (exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Mod, exp.IntDiv, exp.Neg)
_TRANSPARENT = (exp.Paren, exp.Cast, exp.Nullif, exp.Distinct)
_NULLABLE_AGGS = (exp.Sum, exp.Avg, exp.Min, exp.Max)


# ------------------------------------------------------------------------ R4


def _trace_nullable(scope: Scope, qcol: tuple[str, str]) -> bool:
    alias, name = qcol
    rel = scope.relation(alias)
    if rel is None:
        return False
    if rel.kind == "base":
        return (rel.table, name) in NULLABLE_COLUMNS
    if rel.kind in ("cte", "derived") and rel.scope is not None:
        out = next((o for o in rel.scope.outputs if o.name == name), None)
        if out is None or out.source is None:
            return False
        return _trace_nullable(rel.scope, out.source)
    return False


def _column_identity(scope: Scope, col: exp.Column) -> tuple[str, str]:
    return scope.resolve_column(col) or ("?", col.name.lower())


def _guarded_by_case(scope: Scope, case: exp.Case, col: exp.Column) -> bool:
    ident = _column_identity(scope, col)
    for branch in case.args.get("ifs") or []:
        cond = branch.args.get("this")
        if cond is None:
            continue
        for c in cond.find_all(exp.Column):
            if _column_identity(scope, c) == ident:
                return True
    return False


def _outermost_arithmetic(node: exp.Expression) -> exp.Expression:
    while isinstance(node.parent, _ARITHMETIC + (exp.Paren, exp.Cast)):
        node = node.parent
    return node


def _classify_use(scope: Scope, col: exp.Column) -> tuple[str, exp.Expression] | None:
    """Follow a nullable value upward until it is handled, consumed or used in arithmetic."""
    # A CASE anywhere above the column whose conditions test the column guards it.
    anc = col.parent
    while anc is not None and not isinstance(anc, exp.Select):
        if isinstance(anc, exp.Case) and _guarded_by_case(scope, anc, col):
            return None
        anc = anc.parent
    child: exp.Expression = col
    cur = col.parent
    opaque = False
    while cur is not None and not isinstance(cur, exp.Select):
        if isinstance(cur, _TRANSPARENT):
            pass
        elif isinstance(cur, _ARITHMETIC):
            kind = "inconclusive" if opaque else "match"
            return kind, _outermost_arithmetic(cur)
        elif isinstance(cur, exp.Coalesce):
            return None
        elif isinstance(cur, exp.If):
            if child is cur.args.get("this"):
                return None
        elif isinstance(cur, exp.Case):
            if child is cur.args.get("this") or _guarded_by_case(scope, cur, col):
                return None
        elif isinstance(cur, _NULLABLE_AGGS):
            pass
        elif isinstance(cur, (exp.AggFunc, exp.Window)):
            return None
        elif isinstance(cur, exp.Func):
            opaque = True
        else:
            return None
        child = cur
        cur = cur.parent
    return None


@register_rule
class R4NullSensitiveAggregation:
    rule_id = "R4"

    def evaluate(self, ctx: AuditContext) -> list[RuleResult]:
        results: dict[tuple[str, str], RuleResult] = {}
        for scope in ctx.analysis.scopes:
            if scope.kind != "select" or not isinstance(scope.node, exp.Select):
                continue
            own, _ = _own_nodes(scope.node)
            for col in own:
                if not isinstance(col, exp.Column):
                    continue
                name = col.name.lower()
                qcol = scope.resolve_column(col)
                if qcol is None:
                    if name not in _NULLABLE_NAMES:
                        continue
                    unresolved = True
                else:
                    if not _trace_nullable(scope, qcol):
                        continue
                    unresolved = False
                used = _classify_use(scope, col)
                if used is None:
                    continue
                kind, node = used
                text = fragment(node)
                if kind == "match" and not unresolved:
                    results[("match", text)] = match(
                        "R4",
                        text,
                        "discount_minor_units can be NULL and is used in arithmetic without "
                        "COALESCE or a NULL guard, so a NULL discount makes the result NULL",
                    )
                else:
                    reason = (
                        "the discount_minor_units reference could not be resolved"
                        if unresolved
                        else "the nullable discount reaches arithmetic through a function "
                        "the Auditor cannot analyse"
                    )
                    results.setdefault(("inconclusive", text), inconclusive("R4", reason, text))
        return [results[k] for k in sorted(results)]


# ------------------------------------------------------------------------ R5

_ORDER_LEVEL_TABLES = frozenset({"orders", "customers"})
_ORDER_LEVEL_COLUMNS = frozenset({"order_id", "customer_id"})


def _refund_relations(scope: Scope):
    for rel in scope.relations:
        if rel.kind == "base" and rel.table == "refunds" and not rel.null_supplying:
            yield rel


def _group_level(scope: Scope) -> str:
    """'order' when grouped at order/customer level, 'unknown' when group columns
    cannot be resolved, 'other' otherwise, 'none' when there is no GROUP BY."""
    if not scope.has_group_by:
        return "none"
    if scope.group_columns is None:
        return "unknown"
    for alias, name in scope.group_columns:
        rel = scope.relation(alias)
        if name in _ORDER_LEVEL_COLUMNS or (rel is not None and rel.table in _ORDER_LEVEL_TABLES):
            return "order"
    return "other"


def _has_non_refund_measure(scope: Scope) -> bool | None:
    """True when an aggregate measures something other than refunds only;
    None when an aggregate's columns cannot be resolved."""
    undetermined = False
    for agg in scope.aggregates:
        cols = list(agg.find_all(exp.Column))
        if not cols:
            return True  # COUNT(*) and similar count joined rows
        for c in cols:
            q = scope.resolve_column(c)
            if q is None:
                undetermined = True
                continue
            rel = scope.relation(q[0])
            if rel is None or rel.table != "refunds":
                return True
    return None if undetermined else False


@register_rule
class R5InnerJoinDropsOrderless:
    rule_id = "R5"

    def evaluate(self, ctx: AuditContext) -> list[RuleResult]:
        results: dict[tuple[str, str], RuleResult] = {}
        for scope in ctx.analysis.scopes:
            if scope.kind != "select" or len(scope.relations) < 2 or not scope.aggregates:
                continue
            refunds = list(_refund_relations(scope))
            if not refunds:
                continue
            level = _group_level(scope)
            if level == "order":
                order_level: bool | None = True
            elif level == "unknown":
                order_level = None
            elif level == "other":
                order_level = False
            else:  # no GROUP BY: a total over the joined rows
                order_level = _has_non_refund_measure(scope)
                if order_level is not None and not any(
                    r.table in _ORDER_LEVEL_TABLES or r.table == "order_items"
                    for r in scope.relations
                    if r.kind == "base"
                ):
                    order_level = False
            if order_level is False:
                continue
            for rel in refunds:
                join = scope.join_for(rel.alias)
                node = join.node if join is not None and join.node is not None else rel.node
                text = fragment(node) if node is not None else "refunds"
                if order_level is None:
                    results.setdefault(
                        ("inconclusive", text),
                        inconclusive(
                            "R5", "the grouping or measures of this scope could not be resolved", text
                        ),
                    )
                else:
                    results[("match", text)] = match(
                        "R5",
                        text,
                        "refunds is reached by an inner or comma join in an order-level or "
                        "customer-level total, so orders without refunds are dropped; "
                        "use LEFT JOIN or aggregate refunds separately",
                    )
        return [results[k] for k in sorted(results)]
