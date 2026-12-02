"""Scope-by-scope query analysis shared by the Auditor rules.

Each SELECT body, set operation, CTE, derived table and subquery is a Scope.
Scopes are analysed innermost first. For each scope the analysis records its
relations (base tables or already-analysed derived relations), the
classification of each join, the uniqueness keys of its joined row set and of
its output, and constructs that make grain analysis unreliable ("features").

Uniqueness keys are sets of column sets. ``frozenset()`` means "no key known";
``frozenset({frozenset()})`` means "at most one row" (the empty key).

Pure and deterministic: a function of the AST only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from itertools import product

from sqlglot import exp

from .schema import CASE_COLUMNS, PRIMARY_KEYS, is_fk_pair

ColumnKey = frozenset[str]
Keys = frozenset[ColumnKey]
QualifiedColumn = tuple[str, str]  # (relation alias, column name), lowercase
QualifiedKey = frozenset[QualifiedColumn]
QualifiedKeys = frozenset[QualifiedKey]

NO_KEYS: Keys = frozenset()
SINGLE_ROW: Keys = frozenset({frozenset()})

# Feature flags that make grain analysis unreliable (rules treat them as Inconclusive).
FEATURE_WINDOW = "window_function"
FEATURE_LATERAL = "lateral"
FEATURE_SET_OPERATION = "set_operation"
FEATURE_CORRELATED = "correlated_subquery"
FEATURE_DISTINCT_AGGREGATE = "distinct_aggregate"
FEATURE_UNSUPPORTED_RELATION = "unsupported_relation"
FEATURE_RECURSIVE_CTE = "recursive_cte"
FEATURE_UNKNOWN_STAR = "unknown_star"


class JoinKind(str, Enum):
    MANY_TO_ONE = "many_to_one"  # new relation unique on the join columns; left rows not multiplied
    ONE_TO_MANY = "one_to_many"  # left join columns are a key; new relation multiplies the left
    ONE_TO_ONE = "one_to_one"
    MANY_TO_MANY = "many_to_many"
    UNKNOWN = "unknown"


@dataclass
class Relation:
    alias: str
    kind: str  # "base" | "cte" | "derived" | "unknown"
    columns: tuple[str, ...]
    keys: Keys
    table: str | None = None  # base table name
    scope: "Scope | None" = None  # defining scope for cte / derived
    node: exp.Expression | None = None
    null_supplying: bool = False


@dataclass(frozen=True)
class JoinInfo:
    relation_alias: str  # the relation being joined in
    join_type: str  # INNER, LEFT, RIGHT, FULL, CROSS (comma joins are CROSS)
    kind: JoinKind
    multiplies_left: bool  # True when a left row can match more than one row of the new relation
    pairs: tuple[tuple[QualifiedColumn, QualifiedColumn], ...]  # (left column, new-relation column)
    fk_backed: bool
    node: exp.Join | None = None


@dataclass(frozen=True)
class OutputColumn:
    name: str
    source: QualifiedColumn | None  # plain column source, if the output is a bare column
    expr: exp.Expression | None = None


@dataclass
class Scope:
    index: int
    kind: str  # "select" | "set_operation"
    node: exp.Expression
    parent: "Scope | None" = None
    relations: list[Relation] = field(default_factory=list)
    joins: list[JoinInfo] = field(default_factory=list)
    children: list["Scope"] = field(default_factory=list)
    outputs: list[OutputColumn] = field(default_factory=list)
    output_keys: Keys = NO_KEYS
    rowset_keys: QualifiedKeys = frozenset()
    aggregates: list[exp.AggFunc] = field(default_factory=list)
    group_columns: frozenset[QualifiedColumn] | None = None
    has_group_by: bool = False
    is_distinct: bool = False
    features: set[str] = field(default_factory=set)
    unresolved: list[str] = field(default_factory=list)

    @property
    def aliases(self) -> list[str]:
        return [r.alias for r in self.relations]

    def relation(self, alias: str) -> Relation | None:
        for rel in self.relations:
            if rel.alias == alias:
                return rel
        return None

    def join_for(self, alias: str) -> JoinInfo | None:
        for j in self.joins:
            if j.relation_alias == alias:
                return j
        return None

    def resolve_column(self, col: exp.Column) -> QualifiedColumn | None:
        """Resolve a column reference to (relation alias, column) within this scope."""
        name = col.name.lower()
        qualifier = col.table.lower() if col.table else ""
        if qualifier:
            rel = self.relation(qualifier)
            if rel is not None and name in rel.columns:
                return (qualifier, name)
            return None
        owners = [r for r in self.relations if name in r.columns]
        if len(owners) == 1:
            return (owners[0].alias, name)
        return None

    def has_blocking_feature(self) -> bool:
        return bool(self.features)

    @property
    def is_single_row(self) -> bool:
        return frozenset() in self.output_keys


@dataclass(frozen=True)
class QueryAnalysis:
    root: Scope
    scopes: tuple[Scope, ...]  # innermost first (post-order), deterministic

    def scope_for(self, node: exp.Expression) -> Scope | None:
        for s in self.scopes:
            if s.node is node:
                return s
        return None


def analyze_query(root: exp.Expression) -> QueryAnalysis:
    """Analyse a validated query AST. Raises only on programming errors."""
    analyzer = _Analyzer()
    scope = analyzer.analyze(root, {}, None)
    return QueryAnalysis(root=scope, scopes=tuple(analyzer.scopes))


# --------------------------------------------------------------------------- helpers


def _ident(value: str | None) -> str:
    return (value or "").lower()


def _split_and(node: exp.Expression | None) -> list[exp.Expression]:
    if node is None:
        return []
    if isinstance(node, exp.Paren):
        return _split_and(node.this)
    if isinstance(node, exp.And):
        return _split_and(node.this) + _split_and(node.expression)
    return [node]


def _is_semi_join(sub: exp.Expression) -> bool:
    """True for the query of ``EXISTS (...)`` or ``x IN (...)`` (optionally negated).

    Semi-joins and anti-joins never multiply the outer row set, so being
    correlated does not make the grain of the outer scope unknown.
    """
    node = sub.parent
    while isinstance(node, (exp.Subquery, exp.Paren)):
        node = node.parent
    if isinstance(node, exp.Exists):
        return True
    return isinstance(node, exp.In) and node.args.get("query") is not None


def _is_query(node: exp.Expression) -> bool:
    return isinstance(node, (exp.Select, exp.SetOperation))


def _own_nodes(select: exp.Select):
    """Yield (node) for expressions owned by this select, and collect nested queries.

    Returns a pair (nodes, subqueries). Nested SELECT/Subquery bodies are not
    descended into. FROM and WITH items are excluded; JOIN ON/USING are included.
    """
    nodes: list[exp.Expression] = []
    subs: list[exp.Expression] = []
    roots: list[exp.Expression] = []
    for key, value in select.args.items():
        if key in ("from_", "with_", "joins", "laterals"):
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, exp.Expression):
                roots.append(item)
    for join in select.args.get("joins") or []:
        for key in ("on", "using"):
            item = join.args.get(key)
            if isinstance(item, exp.Expression):
                roots.append(item)
            elif isinstance(item, list):
                roots.extend(i for i in item if isinstance(i, exp.Expression))

    stack = list(reversed(roots))
    while stack:
        node = stack.pop()
        if isinstance(node, exp.Subquery):
            subs.append(node.this)
            continue
        if _is_query(node):
            subs.append(node)
            continue
        nodes.append(node)
        children = [c for c in node.iter_expressions()]
        stack.extend(reversed(children))
    return nodes, subs


class _Analyzer:
    def __init__(self) -> None:
        self.scopes: list[Scope] = []
        self._counter = 0

    # -- entry -------------------------------------------------------------

    def analyze(
        self, node: exp.Expression, env: dict[str, Relation], parent: Scope | None
    ) -> Scope:
        while isinstance(node, exp.Subquery):
            node = node.this
        if isinstance(node, exp.SetOperation):
            return self._set_operation(node, env, parent)
        if isinstance(node, exp.Select):
            return self._select(node, env, parent)
        scope = self._new_scope("select", node, parent)
        scope.features.add(FEATURE_UNSUPPORTED_RELATION)
        scope.unresolved.append(f"unsupported query node {type(node).__name__}")
        self.scopes.append(scope)
        return scope

    def _new_scope(self, kind: str, node: exp.Expression, parent: Scope | None) -> Scope:
        scope = Scope(index=self._counter, kind=kind, node=node, parent=parent)
        self._counter += 1
        if parent is not None:
            parent.children.append(scope)
        return scope

    # -- set operations ----------------------------------------------------

    def _set_operation(
        self, node: exp.SetOperation, env: dict[str, Relation], parent: Scope | None
    ) -> Scope:
        scope = self._new_scope("set_operation", node, parent)
        scope.features.add(FEATURE_SET_OPERATION)
        env = dict(env)
        self._add_ctes(node, env, scope)
        left = self.analyze(node.this, env, scope)
        right = self.analyze(node.expression, env, scope)
        scope.outputs = [OutputColumn(o.name, None) for o in left.outputs]
        if len(left.outputs) != len(right.outputs):
            scope.unresolved.append("set operation branches differ in column count")
        if node.args.get("distinct") and scope.outputs:
            scope.output_keys = frozenset({frozenset(o.name for o in scope.outputs)})
        self.scopes.append(scope)
        return scope

    # -- select ------------------------------------------------------------

    def _add_ctes(self, node: exp.Expression, env: dict[str, Relation], scope: Scope) -> None:
        with_ = node.args.get("with_")
        if with_ is None:
            return
        if with_.args.get("recursive"):
            scope.features.add(FEATURE_RECURSIVE_CTE)
        for cte in with_.expressions:
            name = _ident(cte.alias_or_name)
            inner = self.analyze(cte.this, env, scope)
            columns = tuple(_ident(o.name) for o in inner.outputs)
            alias_cols = cte.args["alias"].args.get("columns") if cte.args.get("alias") else None
            if alias_cols:
                columns = tuple(_ident(c.name) for c in alias_cols)
            keys = inner.output_keys
            if alias_cols and len(columns) == len(inner.outputs):
                rename = {_ident(o.name): c for o, c in zip(inner.outputs, columns)}
                keys = frozenset(frozenset(rename.get(k, k) for k in key) for key in keys)
            env[name] = Relation(
                alias=name, kind="cte", columns=columns, keys=keys, scope=inner, node=cte
            )

    def _select(self, node: exp.Select, env: dict[str, Relation], parent: Scope | None) -> Scope:
        scope = self._new_scope("select", node, parent)
        env = dict(env)
        self._add_ctes(node, env, scope)

        self._collect_relations(node, env, scope)

        own, subqueries = _own_nodes(node)
        self._analyze_subqueries(subqueries, env, scope)
        self._detect_features(own, scope)
        self._resolve_outputs(node, own, scope)
        self._compute_keys(node, scope)

        self.scopes.append(scope)
        return scope

    # -- relations & joins ---------------------------------------------------

    def _collect_relations(
        self, node: exp.Select, env: dict[str, Relation], scope: Scope
    ) -> None:
        from_ = node.args.get("from_")
        if from_ is not None:
            rel = self._relation(from_.this, env, scope)
            self._add_relation(scope, rel)
            scope.rowset_keys = self._qualify(rel)
        for join in node.args.get("joins") or []:
            rel = self._relation(join.this, env, scope)
            left_aliases = list(scope.aliases)
            self._add_relation(scope, rel)
            self._classify_join(scope, join, rel, left_aliases)

    def _add_relation(self, scope: Scope, rel: Relation) -> None:
        if rel.alias and scope.relation(rel.alias) is not None:
            scope.unresolved.append(f"duplicate relation alias {rel.alias}")
        scope.relations.append(rel)

    @staticmethod
    def _qualify(rel: Relation) -> QualifiedKeys:
        return frozenset(frozenset((rel.alias, c) for c in key) for key in rel.keys)

    def _relation(self, item: exp.Expression, env: dict[str, Relation], scope: Scope) -> Relation:
        if isinstance(item, exp.Table):
            if not isinstance(item.this, exp.Identifier):
                scope.features.add(FEATURE_UNSUPPORTED_RELATION)
                scope.unresolved.append("table function in FROM")
                return Relation(alias=_ident(item.alias_or_name), kind="unknown", columns=(), keys=NO_KEYS)
            name = _ident(item.name)
            alias = _ident(item.alias) or name
            db = item.args.get("db")
            if db is None and name in env:
                src = env[name]
                return Relation(
                    alias=alias, kind="cte", columns=src.columns, keys=src.keys,
                    scope=src.scope, node=item,
                )
            if name in CASE_COLUMNS and (db is None or _ident(db.name) == "case_data"):
                return Relation(
                    alias=alias, kind="base", columns=CASE_COLUMNS[name],
                    keys=frozenset({frozenset({PRIMARY_KEYS[name]})}), table=name, node=item,
                )
            scope.unresolved.append(f"unknown table {name}")
            return Relation(alias=alias, kind="unknown", columns=(), keys=NO_KEYS, node=item)
        if isinstance(item, exp.Subquery):
            inner = self.analyze(item.this, env, scope)
            alias = _ident(item.alias)
            if not alias:
                scope.unresolved.append("derived table without alias")
            columns = tuple(_ident(o.name) for o in inner.outputs)
            alias_cols = item.args["alias"].args.get("columns") if item.args.get("alias") else None
            keys = inner.output_keys
            if alias_cols and len(alias_cols) == len(columns):
                new = tuple(_ident(c.name) for c in alias_cols)
                rename = dict(zip(columns, new))
                keys = frozenset(frozenset(rename.get(k, k) for k in key) for key in keys)
                columns = new
            return Relation(
                alias=alias, kind="derived", columns=columns, keys=keys, scope=inner, node=item
            )
        if isinstance(item, exp.Lateral):
            scope.features.add(FEATURE_LATERAL)
        else:
            scope.features.add(FEATURE_UNSUPPORTED_RELATION)
        scope.unresolved.append(f"unsupported FROM item {type(item).__name__}")
        return Relation(alias=_ident(getattr(item, "alias", "")), kind="unknown", columns=(), keys=NO_KEYS)

    def _classify_join(
        self, scope: Scope, join: exp.Join, rel: Relation, left_aliases: list[str]
    ) -> None:
        side = (join.args.get("side") or "").upper()
        jkind = (join.args.get("kind") or "").upper()
        if side in ("LEFT", "RIGHT", "FULL"):
            join_type = side
        elif jkind == "CROSS" or (not join.args.get("on") and not join.args.get("using")):
            join_type = "CROSS"
        else:
            join_type = "INNER"

        if join_type in ("LEFT", "FULL"):
            rel.null_supplying = True
        if join_type in ("RIGHT", "FULL"):
            for alias in left_aliases:
                r = scope.relation(alias)
                if r is not None:
                    r.null_supplying = True

        pairs: list[tuple[QualifiedColumn, QualifiedColumn]] = []
        unusable = False
        conjuncts = _split_and(join.args.get("on"))
        using = join.args.get("using") or []
        for u in using:
            col = _ident(u.name)
            owner = next(
                (a for a in left_aliases if col in (scope.relation(a).columns if scope.relation(a) else ())),
                None,
            )
            if owner is None or col not in rel.columns:
                unusable = True
            else:
                pairs.append(((owner, col), (rel.alias, col)))

        for conj in conjuncts:
            cols = list(conj.find_all(exp.Column))
            refs_new = any(self._col_alias(scope, c) == rel.alias for c in cols)
            refs_left = any(self._col_alias(scope, c) in left_aliases for c in cols)
            if not (refs_new and refs_left):
                continue  # a filter on one side only; does not define the join cardinality
            if isinstance(conj, exp.EQ) and isinstance(conj.this, exp.Column) and isinstance(
                conj.expression, exp.Column
            ):
                a = self._qualified(scope, conj.this)
                b = self._qualified(scope, conj.expression)
                if a is not None and b is not None:
                    if a[0] == rel.alias and b[0] in left_aliases:
                        pairs.append((b, a))
                        continue
                    if b[0] == rel.alias and a[0] in left_aliases:
                        pairs.append((a, b))
                        continue
            unusable = True  # computed expression, inequality, or unresolved column

        left_keys = scope.rowset_keys
        new_keys = self._qualify(rel)
        right_single = frozenset() in rel.keys

        if not pairs or unusable:
            kind = JoinKind.UNKNOWN
            multiplies = not right_single
            scope.rowset_keys = self._product(left_keys, new_keys)
            scope.joins.append(JoinInfo(rel.alias, join_type, kind, multiplies, tuple(pairs), False, join))
            return

        right_cols = frozenset(c[1] for _, c in pairs)
        left_cols = frozenset(l for l, _ in pairs)
        unique_right = any(key <= right_cols for key in rel.keys)
        left_unique_rowset = any(key <= left_cols for key in left_keys)
        left_unique_rel = any(
            self._relation_key_covered(scope, alias, left_cols) for alias in {a for a, _ in left_cols}
        )

        if unique_right and left_unique_rowset:
            kind = JoinKind.ONE_TO_ONE
        elif unique_right:
            kind = JoinKind.MANY_TO_ONE
        elif left_unique_rowset or left_unique_rel:
            kind = JoinKind.ONE_TO_MANY
        else:
            kind = JoinKind.MANY_TO_MANY

        if unique_right:
            keys = left_keys | (new_keys if left_unique_rowset else frozenset())
            # when left is unique too, the new relation's own keys also hold
        elif left_unique_rowset:
            keys = new_keys
        else:
            keys = self._product(left_keys, new_keys)
        scope.rowset_keys = keys

        fk = False
        for (la, lc), (ra, rc) in pairs:
            lrel, rrel = scope.relation(la), rel
            if lrel and lrel.table and rrel.table and is_fk_pair(lrel.table, lc, rrel.table, rc):
                fk = True
        scope.joins.append(JoinInfo(rel.alias, join_type, kind, not unique_right, tuple(pairs), fk, join))

    @staticmethod
    def _product(left: QualifiedKeys, right: QualifiedKeys) -> QualifiedKeys:
        return frozenset(l | r for l, r in product(left, right))

    @staticmethod
    def _relation_key_covered(scope: Scope, alias: str, cols: frozenset[QualifiedColumn]) -> bool:
        rel = scope.relation(alias)
        if rel is None:
            return False
        mine = frozenset(c for a, c in cols if a == alias)
        return any(key <= mine for key in rel.keys)

    @staticmethod
    def _col_alias(scope: Scope, col: exp.Column) -> str | None:
        q = scope.resolve_column(col)
        return q[0] if q else None

    @staticmethod
    def _qualified(scope: Scope, col: exp.Column) -> QualifiedColumn | None:
        return scope.resolve_column(col)

    # -- subqueries & features -------------------------------------------------

    def _analyze_subqueries(
        self, subqueries: list[exp.Expression], env: dict[str, Relation], scope: Scope
    ) -> None:
        for sub in subqueries:
            child = self.analyze(sub, env, scope)
            if self._is_correlated(child, scope) and not _is_semi_join(sub):
                child.features.add(FEATURE_CORRELATED)
                scope.features.add(FEATURE_CORRELATED)

    @staticmethod
    def _is_correlated(child: Scope, outer: Scope) -> bool:
        local = set(child.aliases)
        outer_aliases: set[str] = set()
        s: Scope | None = outer
        while s is not None:
            outer_aliases.update(s.aliases)
            s = s.parent
        for col in child.node.find_all(exp.Column):
            q = _ident(col.table)
            if q and q not in local and q in outer_aliases:
                # only count references that are not defined by a deeper local scope
                return True
        return False

    @staticmethod
    def _detect_features(own: list[exp.Expression], scope: Scope) -> None:
        for n in own:
            if isinstance(n, exp.Window):
                scope.features.add(FEATURE_WINDOW)
            if isinstance(n, exp.AggFunc):
                scope.aggregates.append(n)
                if any(isinstance(c, exp.Distinct) for c in n.iter_expressions()):
                    scope.features.add(FEATURE_DISTINCT_AGGREGATE)

    # -- outputs ---------------------------------------------------------------

    def _resolve_outputs(self, node: exp.Select, own: list[exp.Expression], scope: Scope) -> None:
        for i, e in enumerate(node.expressions, start=1):
            inner = e.this if isinstance(e, exp.Alias) else e
            if isinstance(inner, exp.Star):
                self._expand_star(scope, None)
                continue
            if isinstance(inner, exp.Column) and isinstance(inner.this, exp.Star):
                self._expand_star(scope, _ident(inner.table))
                continue
            name = _ident(e.alias_or_name) or f"?column?{i}"
            source = scope.resolve_column(inner) if isinstance(inner, exp.Column) else None
            scope.outputs.append(OutputColumn(name=name, source=source, expr=inner))

    def _expand_star(self, scope: Scope, alias: str | None) -> None:
        rels = [r for r in scope.relations if alias is None or r.alias == alias]
        if not rels or any(r.kind == "unknown" for r in rels):
            scope.features.add(FEATURE_UNKNOWN_STAR)
        for r in rels:
            for c in r.columns:
                scope.outputs.append(OutputColumn(name=c, source=(r.alias, c), expr=None))

    def _compute_keys(self, node: exp.Select, scope: Scope) -> None:
        group = node.args.get("group")
        scope.has_group_by = group is not None
        scope.is_distinct = node.args.get("distinct") is not None
        select_exprs = node.expressions

        group_exprs: list[exp.Expression] = []
        if group is not None:
            for g in group.expressions:
                if isinstance(g, exp.Literal) and not g.is_string and g.name.isdigit():
                    idx = int(g.name) - 1
                    if 0 <= idx < len(select_exprs):
                        e = select_exprs[idx]
                        g = e.this if isinstance(e, exp.Alias) else e
                group_exprs.append(g)

        if group_exprs:
            cols: set[QualifiedColumn] = set()
            ok = True
            for g in group_exprs:
                q = scope.resolve_column(g) if isinstance(g, exp.Column) else None
                if q is None:
                    ok = False
                else:
                    cols.add(q)
            scope.group_columns = frozenset(cols) if ok else None

        real_aggs = [a for a in scope.aggregates]
        if group_exprs:
            names: list[str] = []
            ok = True
            for g in group_exprs:
                match = next(
                    (o for o in scope.outputs if o.expr is not None and o.expr == g), None
                )
                if match is None and isinstance(g, exp.Column):
                    q = scope.resolve_column(g)
                    match = next((o for o in scope.outputs if q is not None and o.source == q), None)
                if match is None:
                    ok = False
                    break
                names.append(match.name)
            scope.output_keys = frozenset({frozenset(names)}) if ok else NO_KEYS
        elif real_aggs and not scope.features & {FEATURE_WINDOW}:
            scope.output_keys = SINGLE_ROW
        elif scope.is_distinct:
            names = [o.name for o in scope.outputs]
            scope.output_keys = frozenset({frozenset(names)}) if names else NO_KEYS
        else:
            keys: set[ColumnKey] = set()
            for key in scope.rowset_keys:
                mapped: set[str] = set()
                for qc in key:
                    out = next((o for o in scope.outputs if o.source == qc), None)
                    if out is None:
                        break
                    mapped.add(out.name)
                else:
                    keys.add(frozenset(mapped))
            scope.output_keys = frozenset(keys)
