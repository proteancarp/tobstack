"""Safe-Subset Validator (Requirements 4.3, 4.4, 4.5, 4.10).

Parses learner SQL with SQLGlot (postgres dialect) and accepts only a single
read-only SELECT (optionally with CTEs or set operations) over the four Case
tables, using allowlisted functions. Anything not positively classified as safe
is rejected. Messages are fixed templates per category and never echo SQL text,
parser output or internal details.

The parsed AST is returned on success so the Auditor can reuse it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import sqlglot
from sqlglot import exp

DEFAULT_MAX_QUERY_CHARS = 20_000
CASE_SCHEMA = "case_data"
CASE_TABLES = frozenset({"customers", "orders", "order_items", "refunds"})


class RejectionCategory(str, Enum):
    QUERY_TOO_LONG = "query_too_long"
    UNPARSEABLE = "unparseable"
    MULTIPLE_STATEMENTS = "multiple_statements"
    DATA_MODIFICATION = "data_modification"
    SCHEMA_CHANGE = "schema_change"
    PERMISSION_CHANGE = "permission_change"
    TRANSACTION_OR_SESSION_CONTROL = "transaction_or_session_control"
    FILESYSTEM_ACCESS = "filesystem_access"
    EXTERNAL_OR_NETWORK_DATA_ACCESS = "external_or_network_data_access"
    SIDE_EFFECTING_FUNCTION = "side_effecting_function"
    NON_CASE_DATA_ACCESS = "non_case_data_access"
    UNSUPPORTED_STATEMENT = "unsupported_statement"


MESSAGES: dict[RejectionCategory, str] = {
    RejectionCategory.QUERY_TOO_LONG: "The query text is longer than the maximum allowed length. Shorten it and try again.",
    RejectionCategory.UNPARSEABLE: "The query could not be parsed as SQL. Check the syntax and try again.",
    RejectionCategory.MULTIPLE_STATEMENTS: "Only one SQL statement can be submitted at a time. Remove the extra statements.",
    RejectionCategory.DATA_MODIFICATION: "Statements that change data are not allowed. Only read-only SELECT queries can be run.",
    RejectionCategory.SCHEMA_CHANGE: "Statements that change the schema are not allowed. Only read-only SELECT queries can be run.",
    RejectionCategory.PERMISSION_CHANGE: "Statements that change permissions are not allowed. Only read-only SELECT queries can be run.",
    RejectionCategory.TRANSACTION_OR_SESSION_CONTROL: "Transaction and session control statements are not allowed. Only read-only SELECT queries can be run.",
    RejectionCategory.FILESYSTEM_ACCESS: "Access to the filesystem is not allowed. Query only the case tables.",
    RejectionCategory.EXTERNAL_OR_NETWORK_DATA_ACCESS: "Access to external or network data is not allowed. Query only the case tables.",
    RejectionCategory.SIDE_EFFECTING_FUNCTION: "This query uses a procedure, extension or function that is not permitted. Use only standard calculation functions.",
    RejectionCategory.NON_CASE_DATA_ACCESS: "This query refers to data outside the case tables (customers, orders, order_items, refunds). Query only those tables.",
    RejectionCategory.UNSUPPORTED_STATEMENT: "This kind of statement is not supported. Only read-only SELECT queries can be run.",
}


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    category: RejectionCategory | None = None
    message: str | None = None
    ast: exp.Expression | None = None


def _reject(category: RejectionCategory) -> ValidationResult:
    return ValidationResult(ok=False, category=category, message=MESSAGES[category])


# Node types that are not read-only SELECTs.
_NODE_CATEGORY: tuple[tuple[type, RejectionCategory], ...] = (
    (exp.Insert, RejectionCategory.DATA_MODIFICATION),
    (exp.Update, RejectionCategory.DATA_MODIFICATION),
    (exp.Delete, RejectionCategory.DATA_MODIFICATION),
    (exp.Merge, RejectionCategory.DATA_MODIFICATION),
    (exp.TruncateTable, RejectionCategory.DATA_MODIFICATION),
    (exp.Into, RejectionCategory.DATA_MODIFICATION),
    (exp.Lock, RejectionCategory.DATA_MODIFICATION),
    (exp.Copy, RejectionCategory.FILESYSTEM_ACCESS),
    (exp.Create, RejectionCategory.SCHEMA_CHANGE),
    (exp.Drop, RejectionCategory.SCHEMA_CHANGE),
    (exp.Alter, RejectionCategory.SCHEMA_CHANGE),
    (exp.Comment, RejectionCategory.SCHEMA_CHANGE),
    (exp.Grant, RejectionCategory.PERMISSION_CHANGE),
    (exp.Revoke, RejectionCategory.PERMISSION_CHANGE),
    (exp.Transaction, RejectionCategory.TRANSACTION_OR_SESSION_CONTROL),
    (exp.Commit, RejectionCategory.TRANSACTION_OR_SESSION_CONTROL),
    (exp.Rollback, RejectionCategory.TRANSACTION_OR_SESSION_CONTROL),
    (exp.Set, RejectionCategory.TRANSACTION_OR_SESSION_CONTROL),
    (exp.Use, RejectionCategory.TRANSACTION_OR_SESSION_CONTROL),
)

_TCL = RejectionCategory.TRANSACTION_OR_SESSION_CONTROL
_COMMAND_CATEGORY = {
    "SET": _TCL, "RESET": _TCL, "SHOW": _TCL, "DISCARD": _TCL, "BEGIN": _TCL,
    "START": _TCL, "COMMIT": _TCL, "ROLLBACK": _TCL, "SAVEPOINT": _TCL,
    "RELEASE": _TCL, "LISTEN": _TCL, "NOTIFY": _TCL, "UNLISTEN": _TCL,
    "PREPARE": _TCL, "DEALLOCATE": _TCL,
    "EXECUTE": RejectionCategory.SIDE_EFFECTING_FUNCTION,
    "CALL": RejectionCategory.SIDE_EFFECTING_FUNCTION,
    "DO": RejectionCategory.SIDE_EFFECTING_FUNCTION,
    "COPY": RejectionCategory.FILESYSTEM_ACCESS,
    "LOAD": RejectionCategory.FILESYSTEM_ACCESS,
    "GRANT": RejectionCategory.PERMISSION_CHANGE,
    "REVOKE": RejectionCategory.PERMISSION_CHANGE,
    "VACUUM": RejectionCategory.SCHEMA_CHANGE,
    "ANALYZE": RejectionCategory.SCHEMA_CHANGE,
    "CLUSTER": RejectionCategory.SCHEMA_CHANGE,
    "REINDEX": RejectionCategory.SCHEMA_CHANGE,
    "REFRESH": RejectionCategory.SCHEMA_CHANGE,
    "LOCK": RejectionCategory.DATA_MODIFICATION,
    "CREATE": RejectionCategory.SCHEMA_CHANGE,
    "DROP": RejectionCategory.SCHEMA_CHANGE,
    "ALTER": RejectionCategory.SCHEMA_CHANGE,
}

# Denied functions needing a specific category; any other function outside the
# allowlist is side_effecting_function.
_FS_FUNCTIONS = ("pg_read_file", "pg_read_binary_file", "pg_ls_", "pg_stat_file", "lo_", "pg_file_", "pg_logdir")
_NET_FUNCTIONS = ("dblink", "postgres_fdw", "file_fdw", "pg_read_server")

# SQLGlot expression classes (by name) allowed as function calls.
_ALLOWED_FUNC_CLASSES = frozenset(
    {
        "Sum", "Count", "Avg", "Min", "Max", "AnyValue",
        "Coalesce", "Nullif", "Case", "If", "Greatest", "Least",
        "Cast", "TryCast",
        "Abs", "Round", "Floor", "Ceil", "Sign", "Mod", "Pow", "Sqrt",
        "Length", "Lower", "Upper", "Trim", "Substring", "Concat", "ConcatWs",
        "Left", "Right", "Replace", "Initcap", "Pad",
        "Extract", "TimestampTrunc", "DateTrunc", "CurrentDate", "CurrentTimestamp",
        "CurrentTime", "Date", "DateAdd", "DateSub", "DateDiff", "TsOrDsToDate",
        "RowNumber", "Rank", "DenseRank",
        "Paren", "Between", "In", "Exists", "Distinct", "Window",
    }
)


def _function_category(name: str) -> RejectionCategory:
    n = name.lower()
    if n.startswith(_NET_FUNCTIONS):
        return RejectionCategory.EXTERNAL_OR_NETWORK_DATA_ACCESS
    if n.startswith(_FS_FUNCTIONS):
        return RejectionCategory.FILESYSTEM_ACCESS
    return RejectionCategory.SIDE_EFFECTING_FUNCTION


def _statement_category(node: exp.Expression) -> RejectionCategory | None:
    """Category for a non-SELECT node, or None if the node is not a disallowed statement."""
    if isinstance(node, exp.Command):
        word = str(node.this or "").strip().split(" ")[0].upper()
        return _COMMAND_CATEGORY.get(word, RejectionCategory.UNSUPPORTED_STATEMENT)
    for cls, cat in _NODE_CATEGORY:
        if isinstance(node, cls):
            return cat
    return None


def _cte_names(root: exp.Expression) -> set[str]:
    return {cte.alias_or_name.lower() for cte in root.find_all(exp.CTE) if cte.alias_or_name}


def _check_tables(root: exp.Expression) -> RejectionCategory | None:
    ctes = _cte_names(root)
    for table in root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return RejectionCategory.NON_CASE_DATA_ACCESS  # table function etc.
        name = table.name.lower()
        db = table.args.get("db")
        if table.args.get("catalog") is not None:
            return RejectionCategory.NON_CASE_DATA_ACCESS
        if db is None:
            if name in ctes or name in CASE_TABLES:
                continue
            return RejectionCategory.NON_CASE_DATA_ACCESS
        if db.name.lower() != CASE_SCHEMA or name not in CASE_TABLES:
            return RejectionCategory.NON_CASE_DATA_ACCESS
    return None


def _check_functions(root: exp.Expression) -> RejectionCategory | None:
    for node in root.walk():
        if isinstance(node, exp.Anonymous):
            return _function_category(str(node.name))
        if isinstance(node, (exp.Binary, exp.Unary, exp.Connector)):
            continue  # operators (AND, OR, NOT, arithmetic, comparisons), not function calls
        if isinstance(node, exp.Func) and type(node).__name__ not in _ALLOWED_FUNC_CLASSES:
            return _function_category(type(node).__name__)
    return None


def validate_sql(sql_text: str, max_chars: int = DEFAULT_MAX_QUERY_CHARS) -> ValidationResult:
    """Validate learner SQL against the Safe_Subset. Never raises."""
    try:
        return _validate(sql_text, max_chars)
    except Exception:  # conservative: anything unexpected is a rejection
        return _reject(RejectionCategory.UNPARSEABLE)


def _validate(sql_text: str, max_chars: int) -> ValidationResult:
    if len(sql_text) > max_chars:
        return _reject(RejectionCategory.QUERY_TOO_LONG)

    try:
        parsed = sqlglot.parse(sql_text, read="postgres", error_level=sqlglot.ErrorLevel.RAISE)
    except Exception:
        return _reject(RejectionCategory.UNPARSEABLE)

    statements = [s for s in parsed if s is not None]
    if not statements:
        return _reject(RejectionCategory.UNPARSEABLE)
    if len(statements) > 1:
        return _reject(RejectionCategory.MULTIPLE_STATEMENTS)
    root = statements[0]

    if not isinstance(root, (exp.Select, exp.SetOperation)):
        # SQLGlot reads "<word> <word>" (e.g. START TRANSACTION) as an aliased column.
        if isinstance(root, exp.Alias) and isinstance(root.this, exp.Column) and not root.this.table:
            by_word = _COMMAND_CATEGORY.get(root.this.name.upper())
            if by_word is not None:
                return _reject(by_word)
        return _reject(_statement_category(root) or RejectionCategory.UNSUPPORTED_STATEMENT)

    # No non-SELECT node anywhere (closes writable CTEs, SELECT ... INTO, FOR UPDATE).
    for node in root.walk():
        cat = _statement_category(node)
        if cat is not None:
            return _reject(cat)

    cat = _check_tables(root)
    if cat is not None:
        return _reject(cat)

    cat = _check_functions(root)
    if cat is not None:
        return _reject(cat)

    return ValidationResult(ok=True, ast=root)
