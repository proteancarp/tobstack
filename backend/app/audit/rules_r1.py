"""Rule R1: fan-out aggregation.

An aggregate over a measure is only correct when the row set it aggregates is
still unique on the primary key of the relation that *owns* the measure.
Grouping keys do not repair a multiplied row set, and pre-aggregating a
measure per order and then joining the result back to order-item grain does
not help either: the derived relation is unique on ``order_id``, but after the
join the row set has many rows per ``order_id``.

Decision order per aggregate (design.md, "R1 Fan-out aggregation"):

1. An UNSAFE determination (owner key provably not unique in the joined row
   set) is final and is a Finding.
2. Otherwise, if grain cannot be established (window functions, LATERAL, set
   operations, correlated subqueries, non-key or computed joins, owners with
   no known key, ``SUM/AVG(DISTINCT)``, ...) the result is Inconclusive.
3. Otherwise the aggregate is SAFE.

MIN and MAX are unaffected by duplicated rows and are not checked. A
``COUNT(DISTINCT ...)`` cannot be inflated by repeated rows and is SAFE.
"""

from __future__ import annotations

from sqlglot import exp

from .registry import AuditContext, AuditRuleId, RuleResult, fragment, inconclusive, match, register_rule
from .schema import FOREIGN_KEYS, PRIMARY_KEYS
from .scope import (
    FEATURE_DISTINCT_AGGREGATE,
    JoinInfo,
    JoinKind,
    Relation,
    Scope,
)

_RULE = AuditRuleId.R1_FAN_OUT

_FINDING_REASON = (
    "This aggregate sums or counts rows after a join that repeats rows of the table the "
    "measure comes from. In this Case, joining refunds (or a per-order refund total) to "
    "order_items repeats each refund once per item row of its order, so the refund amount is "
    "counted several times and net sales are understated. Aggregate each measure in its own "
    "query or CTE at order grain or coarser, then combine the results."
)


@register_rule
class FanOutRule:
    rule_id = _RULE.value

    def evaluate(self, ctx: AuditContext) -> list[RuleResult]:
        results: list[RuleResult] = []
        for scope in ctx.analysis.scopes:
            if scope.kind == "set_operation":
                if any(_has_measure_aggregate(c) for c in scope.children):
                    results.append(
                        inconclusive(
                            _RULE,
                            "The query combines aggregates with a set operation (UNION, "
                            "INTERSECT or EXCEPT), so the grain of each aggregate cannot be "
                            "established.",
                            fragment(scope.node),
                        )
                    )
                continue
            for agg in scope.aggregates:
                if not isinstance(agg, (exp.Sum, exp.Avg, exp.Count)):
                    continue
                results.extend(_check_aggregate(scope, agg))
        return results


# --------------------------------------------------------------------------- helpers


def _has_measure_aggregate(scope: Scope) -> bool:
    if any(isinstance(a, (exp.Sum, exp.Avg, exp.Count)) for a in scope.aggregates):
        return True
    return any(_has_measure_aggregate(c) for c in scope.children)


_BLOCKING_IGNORED = {FEATURE_DISTINCT_AGGREGATE}


def _check_aggregate(scope: Scope, agg: exp.AggFunc) -> list[RuleResult]:
    part = fragment(agg)

    is_distinct = isinstance(agg.this, exp.Distinct)
    if is_distinct and isinstance(agg, exp.Count):
        return []  # repeated rows cannot inflate a distinct count
    if is_distinct:
        return [
            inconclusive(
                _RULE,
                "SUM(DISTINCT) and AVG(DISTINCT) de-duplicate values, not rows, so the grain "
                "of this aggregate cannot be established.",
                part,
            )
        ]

    owners, owners_resolved = _owners(scope, agg)

    # 1. UNSAFE is final.
    state = _fan_out_state(scope, owners)
    if state == "unsafe":
        return [match(_RULE, part, _FINDING_REASON)]

    # 2. Cannot establish grain -> Inconclusive.
    blocker = _blocker(scope, owners_resolved)
    if blocker is None and state == "unknown":
        blocker = "the key of the table or derived result that supplies the measure is unknown"
    if blocker is not None:
        return [
            inconclusive(
                _RULE,
                f"The grain of this aggregate cannot be established: {blocker}.",
                part,
            )
        ]
    return []


def _owners(scope: Scope, agg: exp.AggFunc) -> tuple[list[Relation], bool]:
    """Relations owning the measure columns. COUNT(*) is owned by every relation."""
    if isinstance(agg, exp.Count) and isinstance(agg.this, exp.Star):
        return list(scope.relations), True
    owners: dict[str, Relation] = {}
    resolved = True
    for col in agg.find_all(exp.Column):
        q = scope.resolve_column(col)
        if q is None:
            resolved = False
            continue
        rel = scope.relation(q[0])
        if rel is not None:
            owners[rel.alias] = rel
    if not owners and resolved:
        # constant measure such as SUM(1): counts rows of the whole row set
        return list(scope.relations), True
    return list(owners.values()), resolved


def _blocker(scope: Scope, owners_resolved: bool) -> str | None:
    features = scope.features - _BLOCKING_IGNORED
    if features:
        names = ", ".join(sorted(f.replace("_", " ") for f in features))
        return f"the query uses {names}"
    if scope.unresolved:
        return scope.unresolved[0]
    if any(r.kind == "unknown" for r in scope.relations):
        return "a relation in the query cannot be resolved"
    if not owners_resolved:
        return "a column in the aggregate cannot be resolved to a relation"
    return None


def _keyish(scope: Scope, alias: str, col: str, depth: int = 0) -> bool:
    """True when the column is a primary key, a foreign key or in a known key (by provenance)."""
    rel = scope.relation(alias)
    if rel is None or depth > 8:
        return False
    if rel.kind == "base" and rel.table:
        return PRIMARY_KEYS.get(rel.table) == col or (rel.table, col) in FOREIGN_KEYS
    if any(col in key for key in rel.keys):
        return True
    inner = rel.scope
    if inner is not None:
        for out in inner.outputs:
            if out.name == col and out.source is not None:
                return _keyish(inner, out.source[0], out.source[1], depth + 1)
    return False


def _trusted(scope: Scope, j: JoinInfo) -> bool:
    if j.kind is JoinKind.UNKNOWN:
        return j.join_type == "CROSS" and not j.multiplies_left
    return all(_keyish(scope, l[0], l[1]) and _keyish(scope, r[0], r[1]) for l, r in j.pairs)


def _fan_out_state(scope: Scope, owners: list[Relation]) -> str:
    """Return "unsafe", "safe" or "unknown" for the given measure owners."""
    if not scope.joins or not owners:
        return "safe"

    if all(_trusted(scope, j) for j in scope.joins):
        keys = scope.rowset_keys
        if not keys:
            return "unknown"
        unknown = False
        for rel in owners:
            rel_keys = frozenset(frozenset((rel.alias, c) for c in k) for k in rel.keys)
            if not rel_keys:
                unknown = True
                continue
            if not any(rk <= ok for rk in keys for ok in rel_keys):
                return "unsafe"
        return "unknown" if unknown else "safe"

    # Some join has an unreliable condition: only joins we can trust may prove a fan-out.
    multiplied: set[str] = set()
    aliases = scope.aliases
    for j in scope.joins:
        if not _trusted(scope, j) or not j.multiplies_left:
            continue
        idx = aliases.index(j.relation_alias) if j.relation_alias in aliases else len(aliases)
        multiplied.update(aliases[:idx])
        if j.kind is JoinKind.MANY_TO_MANY:
            multiplied.add(j.relation_alias)
    if any(r.alias in multiplied for r in owners):
        return "unsafe"
    return "unknown"
