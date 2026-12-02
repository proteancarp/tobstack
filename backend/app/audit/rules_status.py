"""Rules R2 and R3: monetary aggregates must be restricted to eligible rows.

R2 concerns refund status: an aggregate of ``refunds.amount_minor_units`` needs a
``refunds.status = 'Completed'`` predicate. R3 concerns order status: an
aggregate of an ``order_items`` or ``refunds`` money measure needs the owning
order constrained to ``Completed`` (``orders.status = 'Completed'`` through a
join, or a semi-join ``order_id IN (SELECT ... FROM orders WHERE status =
'Completed')``).

Candidate predicates are the top-level AND conjuncts of WHERE, of INNER/CROSS
JOIN ON, and of the ON of a LEFT JOIN only for its null-supplying relation, plus
conditional-aggregation CASE conditions and FILTER clauses. Each candidate is
classified as Satisfied, Admits-other, Wrong-place or Unresolvable. Result for an
aggregate: no match if any candidate is Satisfied; Inconclusive if any is
Unresolvable; otherwise a Finding.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from sqlglot import exp

from .registry import (
    AuditContext,
    AuditRuleId,
    RuleResult,
    fragment,
    inconclusive,
    match,
    register_rule,
)
from .scope import QueryAnalysis, Scope

MEASURES: dict[str, frozenset[str]] = {
    "refunds": frozenset({"amount_minor_units"}),
    "order_items": frozenset({"quantity", "unit_price_minor_units", "discount_minor_units"}),
}
ELIGIBLE = "Completed"


class State(Enum):
    SATISFIED = "satisfied"
    INCONCLUSIVE = "inconclusive"
    ABSENT = "absent"


@dataclass(frozen=True)
class Outcome:
    state: State
    notes: tuple[str, ...] = ()


ABSENT = Outcome(State.ABSENT)


def merge(outcomes: list[Outcome]) -> Outcome:
    if any(o.state is State.SATISFIED for o in outcomes):
        return Outcome(State.SATISFIED)
    notes = tuple(dict.fromkeys(n for o in outcomes for n in o.notes))
    if any(o.state is State.INCONCLUSIVE for o in outcomes):
        return Outcome(State.INCONCLUSIVE, notes)
    return Outcome(State.ABSENT, notes)


# ----------------------------------------------------------------- tracing

Chain = list[tuple[Scope, str, str]]  # (scope, relation alias, column name)


def trace(scope: Scope, alias: str, col: str, depth: int = 0) -> tuple[Chain, str] | None:
    """Follow a pass-through column through CTEs and derived tables to a base table."""
    rel = scope.relation(alias)
    if rel is None or depth > 20:
        return None
    here = (scope, alias, col)
    if rel.kind == "base" and rel.table:
        return [here], rel.table
    if rel.kind in ("cte", "derived") and rel.scope is not None:
        out = next((o for o in rel.scope.outputs if o.name == col), None)
        if out is None or out.source is None:
            return None
        inner = trace(rel.scope, out.source[0], out.source[1], depth + 1)
        if inner is None:
            return None
        return [here] + inner[0], inner[1]
    return None


# ----------------------------------------------------------------- helpers


def _unparen(node: exp.Expression) -> exp.Expression:
    while isinstance(node, exp.Paren):
        node = node.this
    return node


def _split_and(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    node = _unparen(node)
    if isinstance(node, exp.And):
        return _split_and(node.this) + _split_and(node.expression)
    return [node]


def _own_columns(node: exp.Expression) -> list[exp.Column]:
    """Columns of an expression, not descending into nested queries."""
    found: list[exp.Column] = []
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (exp.Select, exp.Subquery, exp.SetOperation)):
            continue
        if isinstance(n, exp.Column):
            found.append(n)
        stack.extend(n.iter_expressions())
    return found


def _is_str(n: exp.Expression | None) -> bool:
    return isinstance(n, exp.Literal) and n.is_string


def _scope_conjuncts(scope: Scope) -> list[tuple[str, str | None, exp.Expression]]:
    """(place, join relation alias, conjunct) for WHERE and every JOIN ON."""
    node = scope.node
    out: list[tuple[str, str | None, exp.Expression]] = []
    where = node.args.get("where")
    if where is not None:
        out += [("where", None, c) for c in _split_and(where.this)]
    for join, info in zip(node.args.get("joins") or [], scope.joins):
        place = {"INNER": "inner_on", "CROSS": "inner_on", "LEFT": "left_on"}.get(
            info.join_type, "other_on"
        )
        out += [(place, info.relation_alias, c) for c in _split_and(join.args.get("on"))]
    return out


def _classify(scope: Scope, alias: str, conj: exp.Expression) -> tuple[str, str] | None:
    """Return (class, note) for a conjunct about alias.status, or None if irrelevant."""
    cols = [c for c in _own_columns(conj) if c.name.lower() == "status"]
    if not cols:
        return None
    resolved = [scope.resolve_column(c) for c in cols]
    mine_key = (alias, "status")
    if mine_key not in resolved:
        if any(q is None for q in resolved):
            return "unres", "a status predicate could not be attributed to a relation"
        return None  # a status predicate on a different relation: it does not constrain this one

    def mine(n: exp.Expression) -> bool:
        return isinstance(n, exp.Column) and scope.resolve_column(n) == mine_key

    e = _unparen(conj)
    unres = ("unres", "the status predicate is too complex to analyse")
    if isinstance(e, (exp.EQ, exp.NEQ)):
        left, right = _unparen(e.this), _unparen(e.expression)
        if mine(left) and _is_str(right):
            lit = right.name
        elif mine(right) and _is_str(left):
            lit = left.name
        else:
            return unres
        if isinstance(e, exp.EQ) and lit == ELIGIBLE:
            return "sat", ""
        if isinstance(e, exp.EQ):
            return "admits", f"status = '{lit}' does not select Completed rows"
        return "admits", "a <> predicate admits other statuses"
    if isinstance(e, exp.In):
        if e.args.get("query") is None and mine(_unparen(e.this)) and all(
            _is_str(x) for x in e.expressions
        ):
            values = {x.name for x in e.expressions}
            if values == {ELIGIBLE}:
                return "sat", ""
            return "admits", "an IN list admits statuses other than Completed"
        return unres
    if isinstance(e, exp.Is):
        if mine(_unparen(e.this)) and isinstance(e.expression, exp.Null):
            return "admits", "IS NULL does not select Completed rows"
        return unres
    if isinstance(e, exp.Not):
        inner = _unparen(e.this)
        if isinstance(inner, exp.In) and inner.args.get("query") is None and mine(
            _unparen(inner.this)
        ) and all(_is_str(x) for x in inner.expressions):
            return "admits", "NOT IN admits statuses other than Completed"
        if isinstance(inner, exp.Is) and mine(_unparen(inner.this)) and isinstance(
            inner.expression, exp.Null
        ):
            return "admits", "IS NOT NULL admits every status"
        return unres
    return unres


def _status_outcome(
    scope: Scope,
    alias: str,
    extra: list[exp.Expression],
    is_agg_scope: bool,
    owner_alias: str | None = None,
) -> Outcome:
    """Combine candidate predicates on alias.status in one scope.

    ``owner_alias`` is the relation that owns the measure. A predicate in the ON
    clause of a LEFT JOIN only filters the null-supplying relation's own rows, so
    it counts only when that relation is the measure's owner.
    """
    sat = False
    notes: list[str] = []
    unresolved = False
    for place, join_alias, conj in _scope_conjuncts(scope):
        res = _classify(scope, alias, conj)
        if res is None:
            continue
        cls, note = res
        if place == "other_on":
            unresolved = True
            notes.append("a RIGHT or FULL join is in the path")
        elif place == "left_on" and (join_alias != alias or owner_alias != alias):
            notes.append(
                "the filter is only in the ON clause of a LEFT JOIN, which does not remove "
                "rows of the preserved side that carry the measure"
            )
        elif cls == "sat":
            sat = True
        elif cls == "unres":
            unresolved = True
            notes.append(note)
        else:
            notes.append(note)
    if is_agg_scope:
        for conj in extra:
            res = _classify(scope, alias, conj)
            if res is None:
                continue
            cls, note = res
            if cls == "sat":
                sat = True
            elif cls == "unres":
                unresolved = True
                notes.append(note)
            else:
                notes.append(note)
    if sat:
        return Outcome(State.SATISFIED)
    if unresolved:
        return Outcome(State.INCONCLUSIVE, tuple(dict.fromkeys(notes)))
    return Outcome(State.ABSENT, tuple(dict.fromkeys(notes)))


def _exposes_status(scope: Scope, alias: str) -> bool:
    rel = scope.relation(alias)
    return rel is not None and "status" in rel.columns


def _chain_status_outcome(
    chain: Chain, agg_scope: Scope, extra: list[exp.Expression], owner: bool = True
) -> Outcome:
    """``owner`` is True when each chain relation is itself the measure's owner (R2)."""
    outs = [
        _status_outcome(s, a, extra, s is agg_scope, a if owner else None)
        for s, a, _ in chain
        if _exposes_status(s, a)
    ]
    return merge(outs) if outs else ABSENT


# ----------------------------------------------------------------- order ties


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[tuple[str, str], tuple[str, str]] = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b) -> None:
        self.parent[self.find(a)] = self.find(b)


def _order_components(scope: Scope) -> _UnionFind:
    uf = _UnionFind()
    for _place, _alias, conj in _scope_conjuncts(scope):
        e = _unparen(conj)
        if isinstance(e, exp.EQ) and isinstance(e.this, exp.Column) and isinstance(
            e.expression, exp.Column
        ):
            a, b = scope.resolve_column(e.this), scope.resolve_column(e.expression)
            if a and b:
                uf.union(a, b)
    return uf


def _orders_outcome_for(scope: Scope, alias: str, col: str, analysis: QueryAnalysis,
                        extra: list[exp.Expression], agg_scope: Scope) -> Outcome | None:
    """Status outcome of an orders-like relation, or None when it is not orders."""
    traced = trace(scope, alias, col)
    if traced is None or traced[1] != "orders":
        return None
    return _chain_status_outcome(traced[0], agg_scope, extra, owner=False)


def _select_body(node: exp.Expression) -> exp.Expression:
    while isinstance(node, (exp.Subquery, exp.Paren)):
        node = node.this
    return node


def _exists_outcome(
    e: exp.Exists, scope: Scope, uf: _UnionFind, comp, analysis: QueryAnalysis
) -> Outcome | None:
    """EXISTS (SELECT .. FROM orders o WHERE o.order_id = <measure order_id> AND o.status = ..)."""
    sub_scope = analysis.scope_for(_select_body(e.this))
    if sub_scope is None or sub_scope.kind != "select":
        return None
    where = sub_scope.node.args.get("where")
    for conj in _split_and(where.this if where is not None else None):
        c = _unparen(conj)
        if not (isinstance(c, exp.EQ) and isinstance(c.this, exp.Column)
                and isinstance(c.expression, exp.Column)):
            continue
        for inner, outer in ((c.this, c.expression), (c.expression, c.this)):
            qi = sub_scope.resolve_column(inner)
            qo = scope.resolve_column(outer) if sub_scope.resolve_column(outer) is None else None
            if qi is None or qo is None or qi[1] != "order_id" or uf.find(qo) != comp:
                continue
            return _orders_outcome_for(sub_scope, qi[0], "order_id", analysis, [], sub_scope)
    return None


def _consumer_outcome(
    scope: Scope, alias: str, analysis: QueryAnalysis, agg_scope: Scope
) -> Outcome:
    """Order status enforced where the output of `scope` is consumed.

    Applies only when `scope` outputs one row per order (grouped or unique on a
    column sourced from the measure relation's order_id); the consumer must join
    on that key to an orders relation (or semi-join) restricted to Completed.
    """
    uf = _order_components(scope)
    comp = uf.find((alias, "order_id"))
    keyed = [
        o.name for o in scope.outputs
        if o.source is not None and uf.find(o.source) == comp
        and frozenset({o.name}) in scope.output_keys
    ]
    if not keyed:
        return ABSENT
    outs: list[Outcome] = []
    for consumer in analysis.scopes:
        if consumer is scope or consumer.kind != "select":
            continue
        for rel in consumer.relations:
            if rel.scope is not scope or rel.kind not in ("cte", "derived"):
                continue
            for name in keyed:
                if name in rel.columns:
                    outs.append(
                        _order_status_outcome(
                            consumer, rel.alias, analysis, [], consumer,
                            order_col=name, propagate=False,
                        )
                    )
    return merge(outs) if outs else ABSENT


def _order_status_outcome(
    scope: Scope, alias: str, analysis: QueryAnalysis, extra: list[exp.Expression],
    agg_scope: Scope, order_col: str = "order_id", propagate: bool = True,
) -> Outcome:
    """Is the owning order of the measure relation `alias` constrained to Completed?"""
    uf = _order_components(scope)
    comp = uf.find((alias, order_col))
    outs: list[Outcome] = []
    # orders-like relations joined to the measure relation on order_id
    for rel in scope.relations:
        if rel.alias == alias or "order_id" not in rel.columns:
            continue
        if uf.find((rel.alias, "order_id")) != comp:
            continue
        o = _orders_outcome_for(scope, rel.alias, "order_id", analysis, extra, agg_scope)
        if o is not None:
            outs.append(o)
    # semi-joins: <order_id column> IN (SELECT order_id FROM <orders-like> ...)
    for place, _ja, conj in _scope_conjuncts(scope):
        if place not in ("where", "inner_on"):
            continue
        e = _unparen(conj)
        if isinstance(e, exp.Exists):
            o = _exists_outcome(e, scope, uf, comp, analysis)
            if o is not None:
                outs.append(o)
            continue
        if not isinstance(e, exp.In) or e.args.get("query") is None:
            continue
        col = _unparen(e.this)
        q = scope.resolve_column(col) if isinstance(col, exp.Column) else None
        if q is None or uf.find(q) != comp:
            continue
        sub = e.args["query"]
        while isinstance(sub, exp.Subquery):
            sub = sub.this
        sub_scope = analysis.scope_for(sub)
        if sub_scope is None or sub_scope.kind != "select" or not sub_scope.outputs:
            continue
        src = sub_scope.outputs[0].source
        if src is None or src[1] != "order_id":
            continue
        o = _orders_outcome_for(sub_scope, src[0], "order_id", analysis, [], sub_scope)
        if o is not None:
            outs.append(o)
    local = merge(outs) if outs else ABSENT
    if propagate and local.state is not State.SATISFIED and order_col == "order_id":
        # only a positive result from the consumer changes the verdict
        consumer = _consumer_outcome(scope, alias, analysis, agg_scope)
        if consumer.state is State.SATISFIED:
            return consumer
    return local


# ----------------------------------------------------------------- aggregates


def _conditional_extras(agg: exp.Expression) -> list[exp.Expression]:
    extra: list[exp.Expression] = []
    parent = agg.parent
    if isinstance(parent, exp.Filter) and isinstance(parent.expression, exp.Where):
        extra += _split_and(parent.expression.this)
    for case in agg.find_all(exp.Case):
        default = case.args.get("default")
        if default is not None and not (
            isinstance(default, exp.Null) or (isinstance(default, exp.Literal) and default.name == "0")
        ):
            continue
        for branch in case.args.get("ifs") or []:
            extra += _split_and(branch.this)
    return extra


def _measures(scope: Scope, agg: exp.AggFunc) -> list[tuple[Chain, str]]:
    seen: set[str] = set()
    result: list[tuple[Chain, str]] = []
    for col in _own_columns(agg):
        q = scope.resolve_column(col)
        if q is None or q[0] in seen:
            continue
        traced = trace(scope, q[0], q[1])
        if traced is None:
            continue
        chain, table = traced
        if chain[-1][2] not in MEASURES.get(table, ()):
            continue
        seen.add(q[0])
        result.append((chain, table))
    return result


def _evaluate(ctx: AuditContext, rule_id: AuditRuleId) -> list[RuleResult]:
    results: list[RuleResult] = []
    for scope in ctx.analysis.scopes:
        if scope.kind != "select":
            continue
        for agg in scope.aggregates:
            if not isinstance(agg, (exp.Sum, exp.Avg)):
                continue
            extra = _conditional_extras(agg)
            for chain, table in _measures(scope, agg):
                if rule_id is AuditRuleId.R2_MISSING_REFUND_STATUS:
                    if table != "refunds":
                        continue
                    outcome = _chain_status_outcome(chain, scope, extra)
                    subject = "refund amounts are aggregated without restricting refunds.status to 'Completed'"
                else:
                    outs = [
                        _order_status_outcome(s, a, ctx.analysis, extra, scope)
                        for s, a, _ in chain
                    ]
                    outcome = merge(outs)
                    subject = (
                        f"{table} amounts are aggregated without restricting the owning "
                        "orders.status to 'Completed'"
                    )
                part = fragment(agg)
                detail = f" ({'; '.join(outcome.notes)})" if outcome.notes else ""
                if outcome.state is State.ABSENT:
                    results.append(match(rule_id, part, subject + detail))
                elif outcome.state is State.INCONCLUSIVE:
                    results.append(
                        inconclusive(
                            rule_id,
                            "the status predicate could not be resolved" + detail,
                            part,
                        )
                    )
    return results


@register_rule
class R2MissingRefundStatus:
    rule_id = AuditRuleId.R2_MISSING_REFUND_STATUS.value

    def evaluate(self, ctx: AuditContext):
        return _evaluate(ctx, AuditRuleId.R2_MISSING_REFUND_STATUS)


@register_rule
class R3MissingOrderStatus:
    rule_id = AuditRuleId.R3_MISSING_ORDER_STATUS.value

    def evaluate(self, ctx: AuditContext):
        return _evaluate(ctx, AuditRuleId.R3_MISSING_ORDER_STATUS)
