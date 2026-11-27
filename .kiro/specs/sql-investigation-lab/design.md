# Design Document

## Overview

The SQL Investigation Lab is a hosted single-page application in which a learner investigates a single incident ("Vanishing Ledger Cents") by running real, learner-written SQL against a fixed dataset, recording hypotheses and evidence, receiving deterministic rule-based audit feedback and AI-or-scripted challenges, and submitting a root-cause report before unlocking a transfer challenge. There are no user accounts; all state is keyed by an anonymous, server-issued session.

The system has three deployable parts:

- A **React + TypeScript SPA** (Vite build) that renders the stages (brief, hypothesise, investigate, challenge, report, transfer) and talks to the backend only via a same-origin JSON API.
- A **FastAPI backend** (Python), run as **exactly one Uvicorn worker in exactly one replica**, that owns all business logic: safe-subset validation, query execution, auditing, reasoning graph, hints, prosecutor, report/transfer comparison, session and consent management.
- A **single PostgreSQL instance** holding two logically separate schemas: `case_data` (the fixed, read-only Dataset) and `app` (session/application state). Five database roles with disjoint duties (see "Database Roles and Grants") enforce the boundaries at the database layer: learner SQL runs as `lab_learner_ro` against `case_data` only; the application persists as `lab_app` against `app` only; the Reference_Computation and Dashboard_Logic figure run as `lab_reference_ro`; migrations and seeding run as `lab_migrator` at deploy time only; the retention purge runs as `lab_maintenance`.

The Dataset, Dashboard_Logic and Reference_Computation are fixed at deploy time (seeded once, verified by an invariant checker). The per-request hot path is: rate limit (admission) → length check → parse and validate SQL → audit → execute under tight limits if valid → append one immutable Execution_Record (with its Audit_Outcome) → return result.

## Architecture

```mermaid
flowchart TB
    subgraph Browser
        SPA["React + TypeScript SPA (Vite)\nCodeMirror editor, React Flow graph"]
    end

    subgraph Backend["FastAPI Backend (single container, ONE uvicorn worker)"]
        API["API layer (routers, Pydantic schemas,\nCSRF/Origin checks, session resolution)"]
        SessionSvc["Session & Consent Service"]
        QueryExec["Query Executor\n(+ in-process sliding-window rate limiter)"]
        Validator["Safe-Subset Validator (SQLGlot)"]
        Auditor["Auditor (rule engine R1-R5)"]
        RefComp["Reference Computation (Python, pure)\n+ Dashboard_Logic / reference SQL cross-check"]
        ReasoningSvc["Hypothesis / Reasoning Graph Service"]
        AssistSvc["Assistance / Hint Service"]
        Prosecutor["Prosecutor (consent gate, context builder,\nstructured-output validator, fallback)"]
        AIAdapter["AI Provider Adapter (provider-neutral, default OFF)"]
        ReportSvc["Report Service"]
        TransferSvc["Transfer Service"]
    end

    subgraph DB["PostgreSQL (single instance)"]
        CaseSchema["case_data schema\n(customers, orders, order_items, refunds)"]
        AppSchema["app schema\n(sessions, execution_records, ...)"]
    end

    ExternalAI["External AI Provider\n(not selected; behind feature flag, off by default)"]

    SPA -->|"HTTPS JSON, same origin"| API
    API --> SessionSvc
    API --> QueryExec
    API --> ReasoningSvc
    API --> AssistSvc
    API --> Prosecutor
    API --> ReportSvc
    API --> TransferSvc

    QueryExec --> Validator
    QueryExec --> Auditor
    QueryExec -->|"role lab_learner_ro (SELECT only)"| CaseSchema
    QueryExec -->|"role lab_app (append)"| AppSchema

    ReportSvc --> RefComp
    TransferSvc --> RefComp
    RefComp -->|"role lab_reference_ro (SELECT only, separate pool)"| CaseSchema

    Prosecutor --> AIAdapter
    AIAdapter -.->|"only if flag ON and AI_Consent given"| ExternalAI

    SessionSvc -->|"role lab_app"| AppSchema
    ReasoningSvc -->|"role lab_app"| AppSchema
    AssistSvc -->|"role lab_app"| AppSchema
    ReportSvc -->|"role lab_app"| AppSchema
    TransferSvc -->|"role lab_app"| AppSchema

    Migrator["Release job: lab_migrator\n(Alembic + seed, deploy time only)"] -.-> CaseSchema
    Migrator -.-> AppSchema
    Purge["Scheduled purge: lab_maintenance\n(EXECUTE app.purge_inactive_sessions only)"] -.-> AppSchema
```

**Why one Postgres instance with two schemas, not two databases.** A single instance keeps the deployment simple (one managed Postgres add-on) while two schemas plus distinct roles give a real privilege boundary. The role used for learner SQL has `USAGE` on `case_data` and `SELECT` on its four tables only, no grants on `app`, and no `CREATE`/`TEMP`. This is enforced in the database, independent of the application code, which matters because Requirements 4.3 and 4.5 require that no learner submission can ever change data, schema or permissions. A role-level guarantee survives bugs in the SQL parser layer.

**Single-process assumption (explicit).** The rate limiter and the cached Reconciliation/Discrepancy values are in-process. The backend therefore runs one Uvicorn worker in one replica. Running more workers or replicas would break the limiter (each process would allow 30 per minute) and would require a shared store; see Deployment Considerations.

## Technology Choices

| Concern | Recommendation | Alternative considered | Why |
|---|---|---|---|
| Frontend language / build | **React + TypeScript, built with Vite** | Plain JavaScript; Next.js | TypeScript gives compile-time checking of the API contract types shared with the SPA's mocks. Vite is the chosen toolchain; the app is a client-rendered SPA served same-origin, so no SSR framework is needed. |
| SQL parsing / pre-validation | **SQLGlot** (postgres dialect), AST-based allow/deny | Regex/keyword blacklist | SQLGlot gives a real AST so we can check statement type, table references, function calls and join structure instead of pattern-matching strings. See [SQLGlot docs](https://sqlglot.com/sqlglot.html). It is pure Python, and the Auditor rules run on the same AST. |
| DB driver | **Psycopg 3** (async pool) | psycopg2, asyncpg | Psycopg 3 supports async pools, per-pool roles, server-side cursors and `SET LOCAL` patterns through a standard interface. |
| App data access | **SQLAlchemy Core (no ORM) + Alembic** | Hand-rolled SQL, full ORM | Core gives typed, composable statements for the `app` schema. Alembic runs under `lab_migrator`. The learner-query path uses Psycopg directly. |
| API schemas | **Pydantic v2** | Marshmallow | Native to FastAPI; strict parsing is also reused to validate AI responses. |
| Property-based testing | **Hypothesis** | Hand-rolled randomness | Standard Python PBT library with shrinking. Used for pure logic only (see Testing Strategy). |
| Backend test runner | **pytest** | unittest | Fixtures suit the Postgres-backed integration suite. |
| Frontend test runner | **Vitest + React Testing Library** (TypeScript) | Jest | Native to the Vite toolchain. |
| SQL editor component | **CodeMirror 6** | Monaco | Lighter, first-class SQL language package, easier to make fully keyboard-operable (Requirement 15.3). |
| Reasoning graph rendering | **React Flow** | Cytoscape.js | React-native declarative nodes/edges; good keyboard/focus support; small graph. |
| Frontend state | **React Query + local component state** | Redux, Zustand | Nearly all state is server-owned. |
| Rate limiting store | **In-process sliding window, one worker, one replica** | Redis | Single-container deployment; no extra infra. Trade-off documented in Rate Limiter and Deployment. |
| AI provider | **Provider-neutral adapter; none selected; off by default** | Hard-wiring a vendor | Provider selection is a launch gate (Requirement 8.19), not a design decision. |

## Components and Interfaces

### Session Service

Responsibilities: issue and resolve Session tokens, create a Session on first visit or on an invalid/missing token, maintain `last_active_at`, and expose `resolve_session(cookie_value) -> SessionContext`.

```python
class SessionContext:
    session_id: UUID          # internal primary key, never sent to the browser
    created_at: datetime
    last_active_at: datetime
    transfer_started_at: datetime | None   # read from app.transfer_starts, not stored on sessions
```

See "Session Management and Security" for the token, cookie and CSRF design. A scheduled job calls the `app.purge_inactive_sessions` function (Requirement 12.5).

### Consent Service

Records and retrieves AI_Consent: `grant()`, `decline()`, `withdraw()`, `current_state()`. Every call appends a `consent_events` row, so the full decision history is preserved (Requirement 8.7) and "current" is the latest event.

### Safe-Subset Validator

Parses submitted SQL with SQLGlot (postgres dialect) and rejects anything outside the Safe_Subset before execution. Returns `ValidationResult(ok, category, detail, ast | None)`.

0. **Length.** Text longer than `MAX_QUERY_CHARS` (design default 20,000; see Open Technical Decisions) is rejected with category `query_too_long` without parsing.
1. **Parse.** If SQLGlot cannot parse the text, category `unparseable`.
2. **Single statement.** `parse(sql)` must return exactly one statement. Category `multiple_statements`.
3. **Statement type.** The root must be `SELECT` or a `WITH` wrapping a `SELECT`. Other roots map through a type→category table to `data_modification`, `schema_change`, `permission_change` or `transaction_or_session_control`.
4. **Table scope.** Every table reference must resolve to `case_data.{customers, orders, order_items, refunds}` (schema-qualified or not; CTE names and aliases resolve to their definitions). Category `non_case_data_access`.
5. **Function scope.** Every function call must be in an allowlist of scalar/aggregate functions needed for the Case (arithmetic, `SUM`, `COUNT`, `AVG`, `MIN`, `MAX`, `COALESCE`, `NULLIF`, `CASE`, `CAST`, common date/string functions). Denylisted functions (`pg_read_file`, `pg_ls_dir`, `lo_import`, `lo_export`, `dblink*`, `pg_sleep`, `set_config`, `pg_terminate_backend`, `pg_cancel_backend`, and similar) map to `filesystem_access`, `external_or_network_data_access` or `side_effecting_function`; any other unknown function is rejected as `side_effecting_function`.
6. **No non-SELECT node anywhere in the AST** (closes writable CTEs such as `WITH x AS (INSERT ... RETURNING ...)`).

The validator is conservative: anything it cannot positively classify as a safe SELECT is rejected.

### Rate Limiter

An in-process **rolling 60-second sliding window** per session. It is not a fixed-bucket counter.

```python
class SlidingWindowLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, limit: int = 30, window_s: float = 60.0): ...
    async def admit(self, session_id: UUID) -> Admission:
        async with self._lock_for(session_id):
            now = self._clock()
            dq = self._windows[session_id]           # collections.deque[float]
            while dq and dq[0] <= now - self._window_s:   # window is (now-60, now]
                dq.popleft()
            if len(dq) >= self._limit:
                # dq holds ADMITTED timestamps only; dq[0] is the oldest admitted one
                retry_after = math.ceil(dq[0] + self._window_s - now)   # >= 1
                return Admission(admitted=False, retry_after_s=retry_after)   # nothing appended
            dq.append(now)                           # appended only when admitted
            return Admission(admitted=True)
```

- **Clock.** `time.monotonic` in production (immune to wall-clock jumps); an injected fake clock in tests.
- **Which submissions count.** Every SQL submission that reaches the query endpoint is presented to the limiter first, whether it is valid, unparseable, rejected by the Validator or over `MAX_QUERY_CHARS` (20,000 characters). An attempt is **admitted** when fewer than 30 admitted attempts lie in the half-open window `(now - 60, now]`, and admission appends its timestamp. "Admitted" means only that the attempt passed the limiter; it does not mean the attempt will execute. An admitted attempt then goes through length check, parse/validate and audit, and executes against PostgreSQL only if it is valid. Requirement 4.11 forbids more than 30 query executions within one minute. Counting every endpoint submission is stricter than that and therefore satisfies it, and it stops a learner or script from using cheap invalid submissions (parse and audit cost) as an unmetered load source. An attempt that arrives when 30 admitted attempts are already in the window is **rate-limited**: it is recorded with outcome `rate_limited` and `retry_after_s = ceil(oldest admitted timestamp + 60 - now)`, it never executes, and its timestamp is not appended. Limited attempts therefore neither enter nor extend the window, so a learner who waits `retry_after_s` seconds is admitted again however many attempts were refused meanwhile. Requests above the 100,000-byte transport cap are refused with HTTP 413 before the endpoint handler runs; they are not counted and not recorded.
- **Concurrency.** A per-session `asyncio.Lock` (created lazily, held only across the check-and-append, never across database I/O) makes check-then-record atomic, so concurrent requests from one session cannot exceed 30 admissions per window. The lock map and deques are guarded by the single event loop.
- **Memory bound.** A periodic sweep (every 60 seconds) evicts sessions whose deque is empty after pruning, together with their locks.
- **Single instance.** Correctness depends on exactly one API process. With multiple workers or replicas each process would hold its own window and the effective limit would be multiplied; a shared store (Redis, or Postgres advisory locks plus a table) would then be required. This is documented in Deployment and Error Handling residual risks.

### Query Executor

Orchestrates rate limit (admission) → length check → parse/validate → audit → execute if valid → record for one submission. No failure may leak internals.

```python
class ExecutionOutcome(str, Enum):
    SUCCESS = "success"
    ERROR = "error"          # learner SQL error from Postgres
    REJECTED = "rejected"    # failed length / parse / Safe_Subset validation
    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"

class ExecutionResult:
    outcome: ExecutionOutcome
    columns: list[str] | None
    rows: list[tuple] | None          # at most 500
    row_count_returned: int | None
    truncated: bool
    total_row_count: int | None       # exact when not truncated; None (unknown) when truncated
    duration_ms: int
    error_message: str | None         # learner-safe text only
    retry_after_s: int | None
    audit: AuditResult                # always present, see "Audit outcomes for every submission"
```

Sequence for `execute(session_id, sql_text, context) -> ExecutionResult` (`context` is `investigation` or `transfer`):

1. **Rate limit (admission).** `limiter.admit(session_id)` runs first, for every submission that reached the endpoint, valid or not. The result is carried through the remaining steps. If not admitted, the outcome will be `RATE_LIMITED` with `retry_after_s`, and the submission will not be executed.
2. **Length / parse / validate.** Always performed, so the audit can be computed. If the text is over-length, unparseable or rejected by the Validator, the audit result is `Unsupported` with the reason (see below). For an admitted submission the outcome is then `REJECTED` and execution is skipped (go to step 6). For a rate-limited submission the outcome stays `RATE_LIMITED`.
3. **Audit.** Run the Auditor on the validated AST. This is local, deterministic and independent of execution, so it happens for every submission whose text is within `MAX_QUERY_CHARS` and parseable, including ones that are rate-limited, fail or time out (Requirement 7.1). If the submission was rate-limited, skip to step 6; no database round trip is made.
4. **Execute** (admitted and valid submissions only) on a connection from the `lab_learner_ro` pool. Open a transaction and issue `SET TRANSACTION READ ONLY`, `SET LOCAL statement_timeout = '5000ms'`, `SET LOCAL lock_timeout = '2000ms'`, `SET LOCAL idle_in_transaction_session_timeout = '6000ms'`, `SET LOCAL search_path = case_data`. Run the statement on a server-side cursor.
5. **Fetch.** `fetchmany(501)`. If 501 rows arrive, return the first 500 with `truncated = true` and `total_row_count = None` (reported as "total unknown"). If 500 or fewer arrive, `truncated = false` and `total_row_count` equals the number of rows, which is exact. No secondary `COUNT(*)` is ever issued. On SQLSTATE `57014` roll back and return `TIMEOUT` with no partial rows. On any other database error roll back, sanitise and return `ERROR`.
6. **Record.** In **one `lab_app` transaction** append the Execution_Record, which carries the query text, outcome, duration, row data, and the Audit_Outcome with its findings or unsupported reason (the audit fields are NOT NULL columns of the record, so a record without an Audit_Outcome cannot exist). For a Transfer submission the `transfer_attempts` row is appended in the same transaction (see Transfer Service).

### Auditor

A deterministic, AI-free static analyser. It operates on the AST the Validator already produced, so it only sees shapes the Validator accepted, and it adds a design-level guard for constructs it cannot analyse (below).

```python
class AuditRuleId(str, Enum):
    R1_FAN_OUT = "R1"
    R2_MISSING_REFUND_STATUS = "R2"
    R3_MISSING_ORDER_STATUS = "R3"
    R4_NULL_SENSITIVE_AGG = "R4"
    R5_INNER_JOIN_DROPS_ORDERLESS = "R5"

class AuditOutcome(str, Enum):
    FINDINGS = "Findings"
    NO_FINDINGS = "No_Findings"
    UNSUPPORTED = "Unsupported"
    INCONCLUSIVE = "Inconclusive"

class AuditResult:
    outcome: AuditOutcome
    findings: list[AuditFinding]            # rule id, matched query part, reason
    inconclusive_rules: list[AuditRuleId]
    unsupported_reason: str | None
```

#### Audit outcomes for every submission (Requirements 5.1, 7.1, 7.5)

Every Execution_Record has an Audit_Outcome, whatever its execution outcome:

| Submission situation | Execution outcome | Audit_Outcome | Reason recorded |
|---|---|---|---|
| Admitted, text longer than `MAX_QUERY_CHARS` | `rejected` | `Unsupported` | "query text exceeds the maximum length" |
| Admitted, SQLGlot cannot parse | `rejected` | `Unsupported` | "the query cannot be parsed" |
| Admitted, Validator rejects a prohibited category or an out-of-scope relation | `rejected` | `Unsupported` | the category name (for example `data_modification`, `non_case_data_access`) |
| Rate-limited, text longer than `MAX_QUERY_CHARS` | `rate_limited` | `Unsupported` | "query text exceeds the maximum length" |
| Rate-limited, SQLGlot cannot parse | `rate_limited` | `Unsupported` | "the query cannot be parsed" |
| Rate-limited, Validator rejects a prohibited category or an out-of-scope relation | `rate_limited` | `Unsupported` | the category name |
| Rate-limited, parses and validates | `rate_limited` | audited normally | none |
| Admitted, parses and validates, then fails or times out in Postgres | `error` / `timeout` | audited normally | none |
| Admitted, parses and validates, executes | `success` | audited normally | none |

Rate-limited submissions are audited because the audit is local, deterministic and cheap, and Requirement 7.1 attaches an Audit_Outcome to every submitted statement; the learner who retries later sees the same findings on the stored record. The length cap bounds the cost of this decision, and an over-length submission is never parsed. Rate-limited submissions never execute against PostgreSQL. Audit is independent of execution; the Execution_Record and its audit fields are appended in one transaction. Requests refused with HTTP 413 never reach the endpoint and have no record.

#### Outcome precedence (Requirements 7.5 to 7.9)

1. Not parseable, rejected by the Validator, or containing a construct that makes the whole query unanalysable by the Auditor's resolver → `Unsupported` with a reason; no findings and no `No_Findings`.
2. Otherwise evaluate R1 to R5 into `matched`, `not_matched` or `inconclusive` each.
3. Any rule matched → `Findings` (list inconclusive rules alongside).
4. Else any rule inconclusive → `Inconclusive` (name each).
5. Else → `No_Findings`, with the fixed notice that this does not prove the query is correct.

Determinism (Requirement 7.10) follows from the Auditor being a pure function of `(AST, rule set, FK metadata)` with a pinned SQLGlot version.

#### Scope-by-scope analysis (shared by R1 to R5)

The Auditor processes the AST scope by scope: each `SELECT` body, CTE, derived table and scalar subquery is a scope, analysed innermost first.

1. **Resolve relations.** For each scope, resolve every `FROM`/`JOIN` item to either a base table (`case_data.*`) or a derived relation (an already analysed inner scope). Unresolvable aliases make the scope Inconclusive.
2. **Compute output grain and uniqueness keys.** Each relation carries a set of *uniqueness keys* (column sets known to be unique per row). Base tables: their primary key (`customer_id`, `order_id`, `order_item_id`, `refund_id`). A scope with `GROUP BY k1..kn` outputs rows unique on `{k1..kn}`; a scope with aggregates and no `GROUP BY` outputs at most one row (empty key); `SELECT DISTINCT` outputs rows unique on the whole select list. Join output keys are computed by the join rules in step 3.
3. **Classify each join** from known `case_data` cardinalities: `customers` 1–N `orders` (`orders.customer_id`), `orders` 1–N `order_items` (`order_items.order_id`), `orders` 1–N `refunds` (`refunds.order_id`). An equality join `L.a = R.b` is:
   - *many-to-one* (L→R, the row count of L is preserved or reduced) when `{R.b}` is a uniqueness key of R;
   - *one-to-many* (L is multiplied) when `{L.a}` is a uniqueness key of L and `{R.b}` is not of R;
   - *one-to-one* when both are keys;
   - *many-to-many* when neither is a key (for example `refunds.order_id = order_items.order_id`);
   - *unknown* when either side of the condition is a computed expression, a non-key non-FK column pair, an inequality, or the condition is missing or non-equi.

   The uniqueness keys of the joined row set are: the keys of L if R is unique on the join columns; the keys of R if L is unique on them; otherwise the union of the primary keys of both sides (no single-relation key remains unique).
4. **Evaluate aggregates** in the scope using the rule definitions below.

#### R1 Fan-out aggregation

**Principle.** An aggregate over a measure is only correct if the row set it aggregates is still unique on the primary key of the relation that *owns* the measure. Grouping keys do not repair a multiplied row set: `GROUP BY refund_id` over a refunds-to-order_items join still yields one group per refund whose `SUM(amount)` is multiplied by the item count. Pre-aggregating refunds by `order_id` and then joining the result back to order-item grain does **not** prevent fan-out either: the derived relation is unique on `order_id`, but once joined to `order_items` the row set has many rows per `order_id`, so the derived measure repeats once per item.

**Owning relation of a measure.** For `SUM/AVG/COUNT(col)`, the relation (base table or derived scope) that supplies `col`, with its uniqueness key. For `COUNT(*)`, the grain of the scope's row set before aggregation is compared with each joined relation's key (any relation that is multiplied makes the count a fan-out count).

- **UNSAFE (Finding).** An aggregate (`SUM`, `AVG`, `COUNT` of a measure column, or `COUNT(*)`) whose input row set joins the measure's owning relation, or a derived relation at its grain, to another relation that is one-to-many or many-to-many relative to that grain, such that the owner's key is no longer unique in the joined row set. Notably: `refunds` (raw, or pre-aggregated per order) joined to `order_items`, or `order_items` joined to `refunds`. This applies **regardless of `GROUP BY` keys**.
- **SAFE.**
  - Each measure is aggregated in its own scope (CTE, derived table or scalar subquery) whose joins are only many-to-one relative to the measure's grain (for example `refunds → orders → customers`, `order_items → orders → customers`), producing at most one row per order key or coarser, and the per-scope results are combined only with relations at order grain or coarser (or single-row aggregate results).
  - `COUNT(DISTINCT <owning primary key>)`.
  - Conditional aggregation within a single-grain scope.
  - Semi-joins (`IN (SELECT ...)`, `EXISTS`) never multiply the outer row set and are SAFE.
- **INCONCLUSIVE (rule R1 only).** The AST cannot reliably establish grain: joins on non-key or computed expressions, `SUM(DISTINCT)` / `AVG(DISTINCT)` (distinct on a value does not de-duplicate rows), window functions, `LATERAL`, correlated subqueries of unknown cardinality, set operations (`UNION`, `INTERSECT`, `EXCEPT`), derived tables whose uniqueness on the join key cannot be proven from `GROUP BY`/`DISTINCT`/known primary keys, `SELECT *` from an unknown grain, or unresolvable aliases.

Decision order for each aggregate: if any step needed to prove grain hits an INCONCLUSIVE condition and no UNSAFE join has already been found, the result is Inconclusive; an UNSAFE determination is final and a Finding.

Consequences for the Case (Properties 11 and 12):
- **Dashboard_Logic** aggregates refunds in the `fanned_refunds` scope after `refunds → orders → order_items`. The `refunds → orders` join is many-to-one, but `orders → order_items` is one-to-many, so the refunds key is no longer unique in the row set: R1 matches. Its `gross` scope (`order_items → orders`, many-to-one) is SAFE.
- **Reference SQL** aggregates refunds in a scope containing only `refunds` and a semi-join on orders, and aggregates items in a scope containing only `order_items` and a semi-join on orders. Both scopes are SAFE and the final `CROSS JOIN` combines two single-row results: R1 does not match.

#### R2 and R3 Eligibility-status rules

R2 concerns **refund** status; R3 concerns **order** status. Both require the actual predicate, not merely a reference to the column. R3 also covers monetary measures from `order_items` and `refunds`: the owning order must be constrained to `Completed`, so a refund aggregate that is filtered on `refunds.status` but not tied to Completed orders still yields an R3 finding.

For each monetary aggregate, within the scope where it is aggregated, collect candidate predicates on `X.status` for the relevant relation `X` (`refunds` for R2; `orders`, directly or via the join to the measure's order, for R3):

- the top-level `AND` conjuncts of `WHERE`,
- the `ON` conjuncts of `INNER JOIN`s,
- the `ON` conjuncts of a `LEFT JOIN` **only for the null-supplying (right) relation**, because such an `ON` condition filters the right side's contribution but never removes preserved-side rows,
- `CASE WHEN X.status = 'Completed' THEN <measure> [ELSE NULL | 0] END` wrapped by the aggregate (conditional aggregation).

Classification of one candidate predicate:

| Class | Predicate shapes |
|---|---|
| **Satisfied** | `X.status = 'Completed'`; `X.status IN ('Completed')` (single literal); the equivalent conditional-aggregation `CASE`. |
| **Admits other statuses** (not satisfied) | `status <> 'Cancelled'`, `status != ...`, `NOT IN (...)`, `IN` list containing any value besides `'Completed'`, `IS NOT NULL`, a different literal such as `'Pending'`. |
| **Wrong place** (not satisfied) | Filter on a different relation (for example `orders.status` used where refund status is needed); filter on a **preserved-side** table placed only in a `LEFT JOIN ... ON`. |
| **Unresolvable** (inconclusive) | Predicate inside `OR` or `NOT`; use of functions, casts, `LOWER`, `UPPER`, `LIKE` on the column; comparison to a non-literal or to a subquery; predicate applied in an outer scope whose relation to the aggregate scope cannot be resolved; `FULL`/`RIGHT` joins in the path. |

Rule result for an aggregate: **no matched finding** if at least one candidate is *Satisfied*; otherwise **Inconclusive** if any candidate is *Unresolvable*; otherwise **Finding** (none present, or only admitting/wrong-place predicates).

#### R4 NULL-sensitive aggregation

Any arithmetic or aggregate expression that references `order_items.discount_minor_units` (schema-nullable) without `COALESCE(x, 0)`, a `NULLIF`/`IS NULL`-guarded `CASE`, or an equivalent. This rule flags a risk in learner SQL and does not describe a cause of the Dashboard_Logic Discrepancy.

#### R5 Inner join drops orderless rows

An order-level or customer-level aggregation (grouped by order or customer, or an aggregate over `orders`) that reaches `refunds` through `INNER JOIN` or a plain comma join rather than `LEFT JOIN`, so orders without refunds disappear from the totals.

Requirement 7.13 and Property 12 are enforced by CI tests that audit the literal Dashboard_Logic SQL (must contain R1) and the literal reference SQL (must not contain R1).

### Dataset, Dashboard_Logic, and Reference_Computation

**Dataset generator.** A deterministic, seeded Python script (fixed RNG seed, checked in), run once by the migration/seed step under `lab_migrator`, which constructs rows to satisfy every Requirement 2 condition explicitly rather than relying on chance:

- At least one Eligible_Order and one Affected_Order per Customer_Segment (2.5, 2.6), built by per-segment construction.
- At least one Affected_Order with at least 2 Eligible_Refunds (2.7); at least one Eligible_Order with at least 2 items and no refund (2.8); at least one Eligible_Order with exactly 1 item and at least 2 Eligible_Refunds (2.9).
- At least one order per non-eligible order status (2.10); refunds in every status (2.11).
- Order items with NULL and non-NULL `discount_minor_units`, including on Affected_Orders (2.12).
- At least two Affected_Orders with nonzero Refund_Overcount, engineered so that none alone equals the total Discrepancy, for example one contributing roughly 60% and another the remainder (2.15).

The Dataset is immutable thereafter (2.14): no runtime role has write grants on `case_data`.

**Dashboard_Logic.** The deliberately defective query. It uses exactly the `case_data` column names in the Data Models DDL, is fully schema-qualified, and returns one column.

```sql
-- Dashboard_Logic: net sales as the dashboard computes it (defective).
WITH gross AS (
    -- Gross sales at order-item grain for Completed orders. One row per order
    -- item, joined only many-to-one to orders, so no row is multiplied.
    SELECT COALESCE(
               SUM(oi.quantity * oi.unit_price_minor_units
                   - COALESCE(oi.discount_minor_units, 0)),
               0)::bigint AS gross_minor_units
    FROM case_data.order_items AS oi
    JOIN case_data.orders      AS o  ON o.order_id = oi.order_id
    WHERE o.status = 'Completed'
),
fanned_refunds AS (
    -- DEFECT: refunds are joined to order_items BEFORE they are aggregated, so
    -- each Completed refund row appears once per item row of its order.
    SELECT COALESCE(SUM(r.amount_minor_units), 0)::bigint AS refund_minor_units
    FROM case_data.refunds     AS r
    JOIN case_data.orders      AS o  ON o.order_id  = r.order_id
    JOIN case_data.order_items AS oi ON oi.order_id = o.order_id
    WHERE o.status = 'Completed'
      AND r.status = 'Completed'
)
SELECT gross.gross_minor_units - fanned_refunds.refund_minor_units AS net_sales_minor_units
FROM gross
CROSS JOIN fanned_refunds;
```

Why gross is not multiplied and refunds are: the `gross` scope aggregates the measure (`order_items` amounts) over a row set whose only join, to `orders`, is many-to-one, so each item contributes exactly once. The `fanned_refunds` scope aggregates the measure (`refunds.amount_minor_units`) over a row set that adds a one-to-many join (`orders` to `order_items`), so every refund amount repeats once per item row of its order, producing exactly `(item_count - 1) * refund_sum` extra per Affected_Order, which is the Refund_Overcount of the Glossary. Both scopes apply the same eligibility rules as the Reference_Computation (`orders.status = 'Completed'`, `refunds.status = 'Completed'`, NULL discount treated as 0), so eligibility and NULL handling contribute zero to the Discrepancy and the Gross_Sales values agree exactly (Requirements 3.2 to 3.5).

**Independent reference SQL** (cross-check only; refunds are aggregated at refund/order grain without joining `order_items`, and the shape differs from the Dashboard_Logic by using semi-joins):

```sql
-- Reference SQL: correct net sales, written independently of Dashboard_Logic.
WITH gross AS (
    SELECT COALESCE(
               SUM(oi.quantity * oi.unit_price_minor_units
                   - COALESCE(oi.discount_minor_units, 0)),
               0)::bigint AS gross_minor_units
    FROM case_data.order_items AS oi
    WHERE oi.order_id IN (SELECT o.order_id
                          FROM case_data.orders AS o
                          WHERE o.status = 'Completed')
),
refunds_total AS (
    SELECT COALESCE(SUM(r.amount_minor_units), 0)::bigint AS refund_minor_units
    FROM case_data.refunds AS r
    WHERE r.status = 'Completed'
      AND r.order_id IN (SELECT o.order_id
                         FROM case_data.orders AS o
                         WHERE o.status = 'Completed')
)
SELECT gross.gross_minor_units - refunds_total.refund_minor_units AS net_sales_minor_units
FROM gross
CROSS JOIN refunds_total;
```

**Verification performed.** Both queries were executed on a throwaway `postgres:16-alpine` container against the DDL below and a small hand-built fixture (two Completed orders, one Cancelled order, NULL and non-NULL discounts, one two-item order with two Completed refunds, one Pending refund). They parsed and ran without error. The Dashboard_Logic returned 3000 and the reference SQL 3500, a Discrepancy of 500, equal to `(2 - 1) * (300 + 200)` for the single Affected_Order. Executability against the real seeded Dataset is additionally verified by the integration test suite (Testing Strategy).

**Reference_Computation (Python, authoritative).** Implemented independently in Python over raw rows read from `case_data` through `lab_reference_ro`; it does not reuse or modify the Dashboard_Logic SQL (Requirements 3.7, 3.8):

```python
def reference_computation(rows: CaseSnapshot) -> ReferenceResult:
    completed = {o.order_id for o in rows.orders if o.status == "Completed"}
    gross_by_order: dict[int, int] = defaultdict(int)
    for item in rows.order_items:
        if item.order_id in completed:
            gross_by_order[item.order_id] += (
                item.quantity * item.unit_price_minor_units
                - (item.discount_minor_units or 0))
    refund_by_order: dict[int, int] = defaultdict(int)
    for refund in rows.refunds:
        if refund.order_id in completed and refund.status == "Completed":
            refund_by_order[refund.order_id] += refund.amount_minor_units

    gross, refunds = sum(gross_by_order.values()), sum(refund_by_order.values())
    per_segment = defaultdict(int)
    for order_id in completed:
        seg = rows.segment_of_order(order_id)
        per_segment[seg] += gross_by_order.get(order_id, 0) - refund_by_order.get(order_id, 0)
    return ReferenceResult(gross_minor_units=gross, refund_total_minor_units=refunds,
                           net_sales_minor_units=gross - refunds,
                           per_segment_net_revenue=dict(per_segment))
```

The Dashboard_Figure is obtained by running the Dashboard_Logic SQL through `lab_reference_ro`; the Discrepancy is `reconciliation - dashboard_figure`.

**Invariant checker** (startup and CI; fails the build/boot on violation):

- Every order has at least one order item (2.4); every segment has an Eligible_Order and an Affected_Order (2.5, 2.6); NULL and non-NULL discounts exist, including on Affected_Orders (2.12).
- `Discrepancy == Σ over Eligible_Orders of (item_count - 1) * Σ Eligible_Refund amounts`, residual exactly zero (3.6, 3.10).
- Dashboard_Logic Gross_Sales equals Reference_Computation Gross_Sales exactly (3.3, 3.11).
- Reference SQL result equals the Python Reference_Computation net sales (3.9).
- Each Distractor contributes zero to the Discrepancy (3.13), by recomputing with the Distractor's rows removed or neutralised.
- At least two Affected_Orders have nonzero Refund_Overcount and none alone equals the Discrepancy (2.15).

**Reveal gating.** The Reconciliation and Discrepancy are computed at startup under `lab_reference_ro` and held in an in-process cache. No endpoint returns them unless the requesting session has a `report_submissions` row with outcome `matched` (Requirement 10.7). They are never passed to the AI adapter.

### Hypothesis / Reasoning Graph Service

All operations append nodes and edges; nothing is mutated. Every referenced node or execution record is resolved by `(session_id, id)`.

```python
def create_hypothesis(session_id, claim, rationale, confidence) -> ReasoningNode: ...
def link_evidence(session_id, node_id, execution_record_ids, note) -> list[EvidenceLink]: ...
def change_status(session_id, node_id, new_status, evidence_link_ids, interpretation) -> ReasoningNode:
    # rejected when no evidence is linked (6.3, 6.9)
def revise_hypothesis(session_id, prior_node_id, claim, rationale, confidence) -> ReasoningNode: ...
def start_branch(session_id, after_falsified_node_id, claim, rationale, confidence) -> ReasoningNode: ...
```

No function here is invoked as a side effect of query execution (Requirement 6.6).

### Assistance / Hint Service

```python
class HintTier(int, Enum): NUDGE = 1; DIRECTION = 2; NEAR_EXPLICIT = 3
class Phase(str, Enum): INVESTIGATION = "investigation"; TRANSFER = "transfer"
class AssistanceLevel(str, Enum):
    NOT_ATTEMPTED = "Not_Attempted"; UNAIDED = "Unaided"; LIGHT = "Light"; HEAVY = "Heavy"

HINT_CATALOGUE: dict[tuple[Phase, Stage, HintTier], Hint]   # static curated content, no AI (9.12, 9.13)

def request_hint(session_id, phase, stage, requested_tier=None) -> Hint:
    # state-changing: appends an Assistance_Record (9.4). Transfer hints require a transfer_starts row.
    # Reveals the lowest tier not yet revealed for (phase, stage) unless requested_tier is higher (9.3).

def derive_level(records: Sequence[AssistanceRecord], phase: Phase, transfer_started: bool) -> AssistanceLevel:
    if phase is Phase.TRANSFER and not transfer_started:
        return AssistanceLevel.NOT_ATTEMPTED
    mine = [r for r in records if r.phase == phase]
    if not mine:
        return AssistanceLevel.UNAIDED
    if len(mine) <= 3 and max(r.tier for r in mine) <= HintTier.DIRECTION:
        return AssistanceLevel.LIGHT
    return AssistanceLevel.HEAVY
```

`derive_level` is a pure function of the Phase's own append-only records, recomputed on read, so it is monotonically non-decreasing in strictness (Requirements 9.6 to 9.9). The Transfer Phase begins when `POST /api/transfer/start` appends the `transfer_starts` row.

### Prosecutor

Builds a challenge from stored facts only, gates on consent, calls the adapter when permitted, validates the model's structured output, and otherwise returns a scripted Fallback_Challenge.

```python
class ProsecutorContext:
    hypothesis: HypothesisRef            # id, claim, rationale, confidence
    executions: list[ExecutionRef]       # only records linked to this node: id, query_text,
                                         # column names, row_count, <=10 sample rows
    audit_outcome_and_findings: list[AuditFindingRef]   # as stored; ids included
    # excludes: full dataset, >10 rows, unrelated history, session id, learner-identifying data (8.8, 8.9)
```

#### Layered AI output safety

No single control guarantees that a language model will not hint at the answer, so the design layers independent controls.

**(a) Withhold the answer.** The model never receives the Reconciliation, the Discrepancy, the Root_Cause identity, corrected SQL or reference results. It cannot disclose what it is not given. It could still infer a cause from the learner's own queries and results.

**(b) Constrained structured output.** The adapter requests JSON matching this schema (Pydantic model `ChallengeResponse`), and nothing else:

```python
class EvidenceRef(BaseModel):
    type: Literal["hypothesis", "execution_record", "audit_finding"]
    id: str

class ChallengeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_kind: Literal["confidence_vs_evidence", "audit_finding_unaddressed",
                            "falsified_not_revised", "distractor_untested",
                            "alternative_explanation", "evidence_interpretation"]
    question: constr(min_length=10, max_length=400)     # must end with '?'
    evidence_refs: conlist(EvidenceRef, min_length=1, max_length=6)
```

**(c) Validation before display** (`validate_challenge(raw, context) -> ChallengeResponse | Rejection`):
- parse strictly with Pydantic (`extra="forbid"`; no free-form fields);
- `question` ends with `?`, within the length limit, a single paragraph;
- every `evidence_ref` references an item actually present in the ProsecutorContext, and every `audit_finding` ref exists in the stored Auditor output (Requirement 8.10);
- reject SQL-like content: code fences, backticks, and SQL keyword patterns (`SELECT … FROM`, `JOIN`, `GROUP BY`, `WHERE`, DML/DDL keywords);
- reject monetary figures (digit runs, `$` amounts) that do not appear in the context text; as a backstop the server also rejects any number equal to the held Reconciliation or Discrepancy, a blocklist that is defence in depth and not the primary control;
- reject explicit correctness verdicts ("is correct", "is wrong", "you are right", and similar) (Requirement 8.11).

**(d) Fallback.** Any failure (provider timeout at 15 s, provider error, unparseable response, schema or validation failure) returns a scripted Fallback_Challenge chosen from the same inputs. The persisted challenge records `source` (`ai` or `scripted`) and, for fallbacks, a `fallback_reason` (`no_consent`, `flag_off`, `timeout`, `provider_error`, `validation_failed:<check>`).

**(e) Residual risks.** These controls reduce but do not guarantee semantic non-disclosure. A validated question can still paraphrase a hint at the root cause (for example "have you considered how many rows each refund is joined to?"). Mitigations: (1) system-prompt instructions that forbid naming causes or fixes and require questions about the learner's own evidence; (2) every challenge is labelled AI-generated before it is read (8.12); (3) the launch gate (8.19) requires an owner review of sample challenges before the flag is enabled; (4) challenge text is stored in `app.challenges` for owner review within the 30-day Session retention, and the flag can be turned off without a code change; (5) challenges are never counted as Hints, so a leaked nudge does not alter the Assistance_Level, which is an accepted limitation.

```python
def challenge(session_id, node_id) -> Challenge:
    if not consent.current_state(session_id).granted or not settings.ai_prosecutor_enabled:
        return fallback(session_id, node_id, reason="no_consent" / "flag_off")
    context = build_context(session_id, node_id)
    try:
        raw = adapter.generate(context, timeout_s=15)
    except (Timeout, ProviderError):
        return fallback(session_id, node_id, reason="timeout" / "provider_error")
    checked = validate_challenge(raw, context)
    if checked.rejected:
        return fallback(session_id, node_id, reason=f"validation_failed:{checked.check}")
    return persist(Challenge(text=render(checked), source="ai", node_id=node_id))
```

**Fallback selection** is a deterministic scripted picker covering the four required categories (8.16): confidence unsupported by evidence, a conclusion drawn from a query with Audit_Findings, a Falsified Hypothesis not yet revised, and an untested Distractor. The adapter is a `Protocol` with one method, `generate(context, timeout_s) -> str`, provider-neutral, behind `AI_PROSECUTOR_ENABLED` (default `false`) and additionally gated by per-session AI_Consent. No provider is selected.

### Report Service

The flow is: validate completeness → compute the comparison outcome → append **one** immutable `report_submissions` row (plus its child rows) in a single transaction. There is no insert-then-update.

```python
class ReportOutcome(str, Enum):
    REJECTED_INCOMPLETE = "rejected_incomplete"
    FIGURE_MISMATCH = "figure_mismatch"
    CAUSE_MISMATCH = "cause_mismatch"
    BOTH_MISMATCH = "both_mismatch"
    MATCHED = "matched"

def evaluate_report(submission, ref: ReferenceResult, root_cause_id: str) -> ReportEvaluation:
    missing = find_missing_items(submission)              # 10.1, 10.2: includes each under-evidenced Distractor
    if missing:
        return ReportEvaluation(ReportOutcome.REJECTED_INCOMPLETE, missing_items=missing)
    fig = submission.corrected_figure_minor_units == ref.net_sales_minor_units
    cause = submission.selected_cause == root_cause_id
    outcome = (MATCHED if fig and cause else
               FIGURE_MISMATCH if cause else
               CAUSE_MISMATCH if fig else BOTH_MISMATCH)
    return ReportEvaluation(outcome, figure_matches=fig, cause_matches=cause)

def submit_report(session_id, submission) -> ReportResult:
    evaluation = evaluate_report(submission, reference(), ROOT_CAUSE_ID)   # pure, before any write
    with app_db.transaction():
        report_id = insert_report_submission(session_id, submission, evaluation)   # single INSERT incl. outcome
        insert_report_evidence_and_hypotheses(session_id, report_id, submission)   # children, INSERT only
    return build_response(evaluation)       # reveal Reconciliation/Discrepancy only when MATCHED
```

Reveal and the Transfer unlock are **derived from the existence of a `matched` report_submissions row** for the session; no flag is stored or updated. Mismatch responses name which of figure/cause fail and reveal nothing else (10.6).

### Transfer Service

Every transfer submission requires the Transfer Phase to have started (a `transfer_starts` row), is run through the Query_Executor with `context="transfer"`, and appends **both** an Execution_Record (any outcome) and a `transfer_attempts` row, in one transaction.

```python
class TransferOutcome(str, Enum):
    REJECTED = "rejected"                 # validator / parse / length (execution outcome: rejected)
    RATE_LIMITED = "rate_limited"
    EXECUTION_ERROR = "execution_error"
    TIMEOUT = "timeout"
    STRUCTURAL_MISMATCH = "structural_mismatch"   # missing/duplicate/extra segment, wrong field count,
                                                  # non-integer value, or truncated result (>500 rows)
    VALUE_MISMATCH = "value_mismatch"             # only differing segment names are reported
    MATCHED = "matched"

def classify_transfer(execution: ExecutionResult, reference_per_segment: dict[str, int]) -> TransferClassification:
    # pure: maps execution outcome + columns/rows to a TransferOutcome
    # truncation is NOT a separate outcome: a truncated result has more than 3 rows, so it is a
    # structural_mismatch with structural_issue = "too_many_rows".
    # structural check: exactly 2 columns; exactly 3 rows, one per Consumer/Business/Wholesale;
    #                   col 1 positional = segment, col 2 positional = integer cents (aliases ignored)
    # value check: exact integer equality, zero tolerance; row order ignored
```

The attempt count (Requirement 11.13) is the number of `transfer_attempts` rows for the session, so it counts every attempt regardless of outcome. `differing_segments_json` holds segment names only, never values or SQL (11.8). The `transfer_attempts` row is appended after the execution and classification are known, together with the Execution_Record, so neither exists without the other.

## Data Models

### `case_data` schema (fixed, seeded once, read-only to every runtime role)

```sql
CREATE SCHEMA case_data AUTHORIZATION lab_migrator;

CREATE TABLE case_data.customers (
    customer_id      bigint PRIMARY KEY,
    customer_segment text   NOT NULL CHECK (customer_segment IN ('Consumer','Business','Wholesale'))
);

CREATE TABLE case_data.orders (
    order_id    bigint PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES case_data.customers(customer_id),
    status      text   NOT NULL CHECK (status IN ('Completed','Cancelled','Pending','Failed'))
);

CREATE TABLE case_data.order_items (
    order_item_id          bigint  PRIMARY KEY,
    order_id               bigint  NOT NULL REFERENCES case_data.orders(order_id),
    quantity               integer NOT NULL CHECK (quantity > 0),
    unit_price_minor_units bigint  NOT NULL CHECK (unit_price_minor_units >= 0),
    discount_minor_units   bigint  NULL CHECK (discount_minor_units IS NULL OR discount_minor_units >= 0)
);

CREATE TABLE case_data.refunds (
    refund_id          bigint PRIMARY KEY,
    order_id           bigint NOT NULL REFERENCES case_data.orders(order_id),
    status             text   NOT NULL CHECK (status IN ('Completed','Pending','Rejected','Cancelled')),
    amount_minor_units bigint NOT NULL CHECK (amount_minor_units >= 0)
);
-- "every order has at least one order item" (2.4) cannot be a column CHECK; it is enforced by the
-- generator and the invariant checker, run at startup and in CI.
```

All monetary columns are `bigint` cents; no `numeric`/`float` is used for money.

### `app` schema

**Ownership and isolation conventions.** Every table has `session_id uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE`. Every table that other tables reference declares `UNIQUE (session_id, id)`. Every cross-record reference is a **composite foreign key including `session_id`**, so a row in one session can never reference a record of another session. `ON DELETE CASCADE` lets the purge function delete a Session with one statement.

```sql
CREATE SCHEMA app AUTHORIZATION lab_migrator;

CREATE TABLE app.sessions (
    id             uuid PRIMARY KEY,
    token_hash     bytea NOT NULL UNIQUE,        -- SHA-256 of the cookie token; plaintext never stored
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_active_at timestamptz NOT NULL DEFAULT now()   -- the ONLY mutable column in the app schema
);

CREATE TABLE app.execution_records (            -- append-only
    id              uuid PRIMARY KEY,
    session_id      uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    context         text NOT NULL CHECK (context IN ('investigation','transfer')),
    query_text      text NOT NULL,
    submitted_at    timestamptz NOT NULL,
    outcome         text NOT NULL CHECK (outcome IN ('success','error','rejected','timeout','rate_limited')),
    duration_ms     integer NOT NULL,
    row_count       integer NULL,
    truncated       boolean NOT NULL DEFAULT false,
    total_row_count integer NULL,                -- NULL when truncated (total unknown)
    error_message   text NULL,
    columns_json    jsonb NULL,
    rows_json       jsonb NULL,                  -- up to 500 rows, success only
    -- Audit_Outcome is part of the record: no record can exist without one (Req 5.1, 7.1)
    audit_outcome            text  NOT NULL CHECK (audit_outcome IN ('Findings','No_Findings','Unsupported','Inconclusive')),
    audit_unsupported_reason text  NULL,
    audit_findings_json      jsonb NOT NULL DEFAULT '[]',   -- [{rule_id, matched_part, reason}]
    audit_inconclusive_json  jsonb NOT NULL DEFAULT '[]',   -- [rule_id, ...]
    CHECK ((audit_outcome = 'Unsupported') = (audit_unsupported_reason IS NOT NULL)),
    CHECK (truncated = false OR total_row_count IS NULL),
    UNIQUE (session_id, id)
);

CREATE TABLE app.reasoning_nodes (               -- append-only
    id         uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    node_type  text NOT NULL CHECK (node_type IN ('hypothesis','status_change','revision','branch','conclusion')),
    claim      text NULL,
    rationale  text NULL,
    confidence text NULL CHECK (confidence IS NULL OR confidence IN ('Low','Medium','High')),
    status     text NULL CHECK (status IS NULL OR status IN ('Open','Supported','Falsified','Revised')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (session_id, id)
);

CREATE TABLE app.reasoning_edges (               -- append-only
    id           uuid PRIMARY KEY,
    session_id   uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    from_node_id uuid NOT NULL,
    to_node_id   uuid NOT NULL,
    relationship text NOT NULL CHECK (relationship IN ('revised_from','branched_from','supported_by','falsified_by')),
    FOREIGN KEY (session_id, from_node_id) REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, to_node_id)   REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.evidence_links (                -- append-only
    id                  uuid PRIMARY KEY,
    session_id          uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    reasoning_node_id   uuid NOT NULL,
    execution_record_id uuid NOT NULL,
    note                text NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, reasoning_node_id)   REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, execution_record_id) REFERENCES app.execution_records(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.assistance_records (            -- append-only
    id          uuid PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    phase       text NOT NULL CHECK (phase IN ('investigation','transfer')),
    stage       text NOT NULL,
    tier        integer NOT NULL CHECK (tier IN (1,2,3)),
    hint_id     text NOT NULL,
    revealed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.consent_events (                -- append-only
    id          uuid PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    decision    text NOT NULL CHECK (decision IN ('granted','declined','withdrawn')),
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.challenges (                    -- append-only
    id                uuid PRIMARY KEY,
    session_id        uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    reasoning_node_id uuid NOT NULL,
    source            text NOT NULL CHECK (source IN ('ai','scripted')),
    fallback_reason   text NULL,                 -- set when source = 'scripted' after an AI attempt or gate
    challenge_kind    text NOT NULL,
    text              text NOT NULL,
    evidence_refs_json jsonb NOT NULL DEFAULT '[]',
    created_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, reasoning_node_id) REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.report_submissions (            -- append-only; one INSERT carries inputs AND outcome
    id                           uuid PRIMARY KEY,
    session_id                   uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    submitted_at                 timestamptz NOT NULL DEFAULT now(),
    outcome                      text NOT NULL CHECK (outcome IN
        ('rejected_incomplete','figure_mismatch','cause_mismatch','both_mismatch','matched')),
    selected_cause               text NULL,
    explanation                  text NULL,
    corrected_figure_minor_units bigint NULL,
    missing_items_json           jsonb NULL,
    figure_matches               boolean NULL,   -- NULL only for rejected_incomplete
    cause_matches                boolean NULL,
    CHECK ((outcome = 'rejected_incomplete') = (figure_matches IS NULL AND cause_matches IS NULL)),
    CHECK (outcome <> 'matched' OR (figure_matches AND cause_matches)),
    UNIQUE (session_id, id),
    UNIQUE (session_id, id, outcome)
);

CREATE TABLE app.report_evidence (               -- append-only; supporting and Distractor evidence
    id                   uuid PRIMARY KEY,
    session_id           uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    report_submission_id uuid NOT NULL,
    execution_record_id  uuid NOT NULL,
    role                 text NOT NULL CHECK (role IN ('supporting','distractor')),
    distractor_id        text NULL CHECK ((role = 'distractor') = (distractor_id IS NOT NULL)),
    note                 text NOT NULL,
    FOREIGN KEY (session_id, report_submission_id) REFERENCES app.report_submissions(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, execution_record_id)  REFERENCES app.execution_records(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.report_hypotheses (             -- append-only snapshot of each Hypothesis and final status
    session_id           uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    report_submission_id uuid NOT NULL,
    reasoning_node_id    uuid NOT NULL,
    final_status         text NOT NULL,
    PRIMARY KEY (report_submission_id, reasoning_node_id),
    FOREIGN KEY (session_id, report_submission_id) REFERENCES app.report_submissions(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, reasoning_node_id)    REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.transfer_starts (               -- append-only; at most one per session
    session_id        uuid PRIMARY KEY REFERENCES app.sessions(id) ON DELETE CASCADE,
    started_at        timestamptz NOT NULL DEFAULT now(),
    matched_report_id uuid NOT NULL,
    matched_outcome   text NOT NULL DEFAULT 'matched' CHECK (matched_outcome = 'matched'),
    -- the Transfer Phase can only begin after a matched report of the SAME session
    FOREIGN KEY (session_id, matched_report_id, matched_outcome)
        REFERENCES app.report_submissions(session_id, id, outcome) ON DELETE CASCADE
);

CREATE TABLE app.transfer_attempts (             -- append-only
    id                    uuid PRIMARY KEY,
    session_id            uuid NOT NULL REFERENCES app.transfer_starts(session_id) ON DELETE CASCADE,
    execution_record_id   uuid NOT NULL,
    outcome               text NOT NULL CHECK (outcome IN
        ('rejected','rate_limited','execution_error','timeout','structural_mismatch','value_mismatch','matched')),
    structural_issue      text NULL,             -- e.g. missing_segment, duplicate_segment, extra_segment,
                                                 -- wrong_field_count, non_integer_value, too_many_rows
    differing_segments_json jsonb NULL,          -- segment names only
    attempted_at          timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, execution_record_id) REFERENCES app.execution_records(session_id, id) ON DELETE CASCADE,
    UNIQUE (execution_record_id)
);
```

**Mutable columns.** The only mutable column in the whole `app` schema is `sessions.last_active_at`, needed for the 30-day inactivity purge and sliding cookie expiry. Writing it as appended events would add a row per request for no benefit, since the value is operational metadata and not learner evidence. It is updated via a column-level grant, at most once per minute per session, and only on non-GET requests and on `POST /api/session/bootstrap`. All other state changes are appended rows. In particular, the Transfer Phase start is the `transfer_starts` row (not a column on `sessions`), and unlock/reveal are derived from `report_submissions`.

### Database Roles and Grants

| Role | Purpose | Privileges | Used by |
|---|---|---|---|
| `lab_migrator` | Owns both schemas and all objects; runs Alembic migrations, role/grant bootstrap, and the Dataset seed | Owner of `case_data`, `app`, and all objects; `CREATE` | Release job at deploy time only. Its credentials are not present in the running API container. |
| `lab_app` | Runtime persistence for the `app` schema | `USAGE` on `app`; `SELECT, INSERT` on every `app` table; `UPDATE (last_active_at)` on `app.sessions` only. **No `DELETE` anywhere.** No access to `case_data`; no `CREATE`; no `TEMP`. | Session, Reasoning, Assistance, Prosecutor, Report, Transfer services and the Execution_Record writer |
| `lab_learner_ro` | Learner SQL execution | `USAGE` on `case_data`; `SELECT` on its four tables only. No privileges on `app`. No `CREATE`, no `TEMP`. Not a member of any `pg_*` predefined role. `EXECUTE` revoked from `PUBLIC` on risky functions (`pg_sleep` and similar) in addition to the Validator allowlist. `search_path` pinned with `ALTER ROLE ... SET search_path = case_data`. `CONNECTION LIMIT` 10 (pool size is kept below it). `ALTER ROLE ... SET default_transaction_read_only = on`. | Query_Executor only |
| `lab_reference_ro` | Reference_Computation, Dashboard_Logic figure, invariant checker | `USAGE` on `case_data`; `SELECT` on its four tables only. Separate connection pool and credentials. Never used for learner SQL. | Reference/invariant code only |
| `lab_maintenance` | 30-day retention purge | `EXECUTE` on `app.purge_inactive_sessions(timestamptz)` only. No table privileges at all. | Scheduled purge job only |

**Retention purge: SECURITY DEFINER function, chosen over a role with table DELETE.** `app.purge_inactive_sessions(cutoff timestamptz)` is owned by `lab_migrator`, declared `SECURITY DEFINER` with `SET search_path = pg_catalog, app`, and contains fixed logic: `DELETE FROM app.sessions WHERE last_active_at < cutoff`, with `ON DELETE CASCADE` removing all owned rows. `lab_maintenance` receives only `EXECUTE`, so a compromised purge job (or its credentials) cannot delete arbitrary rows, filter by anything but the cutoff, or touch `case_data`. A role with `DELETE` on every table would allow targeted deletion of evidence. `PUBLIC` has `EXECUTE` revoked on the function. The cost is one small function to maintain in a migration.

**Why append-only works at the database layer.** `lab_app` has no `UPDATE` (except the one column) and no `DELETE`. This guarantees Requirements 5.3, 6.8, 9.5, 10.10 and 14.6 even if application code is buggy. Plain missing grants are simpler than triggers, and they fail with a permission-denied error that the backend never triggers in normal operation.

**Default privileges bootstrap** (run by `lab_migrator`):

```sql
REVOKE ALL ON DATABASE tobstack FROM PUBLIC;
REVOKE TEMPORARY ON DATABASE tobstack FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA case_data, app FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE lab_migrator REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES FOR ROLE lab_migrator REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

GRANT CONNECT ON DATABASE tobstack TO lab_app, lab_learner_ro, lab_reference_ro, lab_maintenance;

GRANT USAGE ON SCHEMA case_data TO lab_learner_ro, lab_reference_ro;
GRANT SELECT ON case_data.customers, case_data.orders, case_data.order_items, case_data.refunds
      TO lab_learner_ro, lab_reference_ro;

GRANT USAGE ON SCHEMA app TO lab_app, lab_maintenance;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA app TO lab_app;
GRANT UPDATE (last_active_at) ON app.sessions TO lab_app;
GRANT EXECUTE ON FUNCTION app.purge_inactive_sessions(timestamptz) TO lab_maintenance;
```

Each role has its own credentials supplied through environment variables or a secrets manager (`DB_URL_APP`, `DB_URL_LEARNER_RO`, `DB_URL_REFERENCE_RO`, `DB_URL_MAINTENANCE`, and `DB_URL_MIGRATOR` for the release job only). Credentials are never committed or logged.

### Session isolation

Isolation is enforced at two layers.

1. **Database (composite keys).** Every table carries `session_id`. References to `execution_records`, `reasoning_nodes`, `report_submissions` and `transfer_starts` use composite foreign keys `(session_id, id)`, so for example `evidence_links(session_id, execution_record_id)` cannot point at another session's record; the same applies to challenges → reasoning_nodes, report evidence and Distractor evidence → execution_records, report hypotheses → reasoning_nodes, and transfer attempts → execution_records. This guarantees write-side integrity even if a service-level check is missed.
2. **Service (scoped repositories).** Every repository function takes `session_id` as a required argument and resolves records by `(session_id, id)`. A record that exists in another session and a record that does not exist both produce an identical `404` response with the same body and similar timing, so identifiers cannot be probed across sessions. Routes never accept a session id parameter.

**Postgres row-level security (RLS) as an alternative.** RLS would also protect reads by adding `USING (session_id = current_setting('app.session_id')::uuid)` policies, with the API issuing `SET LOCAL app.session_id` per transaction. Trade-offs: it adds a second, independent read-side barrier, but it requires every transaction to set the setting correctly (a forgotten `SET LOCAL` fails closed but can mask bugs), complicates the pooled `lab_app` connections, the purge function and the test harness, and policy evaluation costs a little per query. **Recommendation:** composite foreign keys plus mandatory session-scoped repositories, verified by cross-session integration tests, and no RLS for the MVP. See Open Technical Decisions.

## Session Management and Security

**Token.** `secrets.token_bytes(32)`, base64url-encoded (256 bits of entropy, above the required 128, Requirement 12.2). Only the SHA-256 hash is stored in `app.sessions.token_hash`; the plaintext token exists only in the cookie. A database read alone therefore cannot be replayed as a cookie. A hash lookup does not need constant-time comparison: the lookup is an indexed equality match on the hash of the presented value, and an attacker cannot learn anything useful about a stored hash from timing because a guess hashes to an unrelated value and the entropy of the secret makes guessing infeasible. Tokens are never logged.

**Cookie.** Name `__Host-tobstack_session`, with attributes `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, and no `Domain` attribute (required by the `__Host-` prefix). The expiry is sliding: each non-GET request and each bootstrap re-sets the cookie with a 30-day `Max-Age`, matching the 30-day inactivity retention, and the server-side `last_active_at` remains the authority. **Development exception:** over `http://localhost` with `APP_ENV=dev`, the cookie is named `tobstack_session` without the `__Host-` prefix and without `Secure`; this is disabled in any other environment and the backend refuses to start in production mode if the cookie is not Secure.

**Cross-site request protection.** The SPA and API are served from the **same origin**; no CORS middleware is installed and no credentialed cross-origin access is allowed. For every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) the API requires all of:

1. `Content-Type: application/json`;
2. an `Origin` header (fallback `Referer`) whose origin is in the configured allowlist (the single deployed origin; `http://localhost:5173` in dev);
3. a custom header `X-Tobstack-CSRF: 1`.

**Choice: custom header plus Origin check, not a double-submit token.** With no CORS allowed, a cross-site page cannot send a request with a custom header (it would trigger a preflight that the server rejects), and `SameSite=Lax` already withholds the cookie from cross-site `POST`s. The Origin check covers browsers or paths where that could fail. A double-submit token adds token storage and rotation without adding protection beyond this in a same-origin anonymous app. **GET endpoints never change learner state.** Liveness (`last_active_at`) is touched only on non-GET requests and on bootstrap.

**Missing or invalid token.** `POST /api/session/bootstrap` creates a new Session and tells the SPA to show a one-time notice that earlier work is not available (Requirement 12.7).

## API Surface (summary)

All endpoints are scoped to the caller's session via the cookie; none accepts a session id. Every state-changing endpoint is `POST`, and all `POST`s are subject to the cross-site checks above.

| Method & Path | Purpose | Notes |
|---|---|---|
| `POST /api/session/bootstrap` | Create or resume session, set cookie | Called on each SPA load |
| `GET /api/case/brief` | Incident brief, Dashboard_Figure, business rules | Never includes Reconciliation/Discrepancy |
| `GET /api/case/schema` | Schema view | |
| `POST /api/queries` | Submit SQL for execution | Body `{sql_text}`; appends an Execution_Record; returns `ExecutionResult` incl. audit |
| `GET /api/queries` | Query_History (paginated, chronological) | Read only |
| `GET /api/queries/{id}` | One Execution_Record with result/error and Audit_Findings | 404 if not owned by session |
| `POST /api/hypotheses` | Create Hypothesis | |
| `POST /api/hypotheses/{id}/evidence` | Link Execution_Records with a note | |
| `POST /api/hypotheses/{id}/status` | Mark Supported/Falsified | Requires evidence |
| `POST /api/hypotheses/{id}/revise` | Create revision node | |
| `POST /api/hypotheses/{id}/branch` | Start a new branch after falsification | |
| `GET /api/reasoning-graph` | Nodes, edges, statuses, timestamps | |
| `GET /api/consent` | Current AI_Consent state and what-would-be-sent notice | Read only |
| `POST /api/consent` | Grant / decline / withdraw | Appends a consent event |
| `POST /api/challenges` | Request a challenge for a Reasoning_Node | Appends a challenge; returns `{text, source}` |
| `POST /api/hints` | Request a Hint | Body `{phase, stage, requested_tier?}`; appends an Assistance_Record |
| `GET /api/assistance-levels` | Both Assistance_Levels with Hint lists | Read only |
| `POST /api/report` | Submit Root_Cause_Report | Appends one submission; returns outcome |
| `GET /api/report/latest` | Most recent submission outcome | Read only |
| `POST /api/transfer/start` | Open the Transfer_Challenge; records the Transfer Phase start | Requires a matched report; idempotent (appends `transfer_starts` once) |
| `POST /api/transfer/answer` | Submit Transfer_Challenge SQL | Requires Transfer Phase started; appends Execution_Record and transfer_attempt |
| `GET /api/transfer/attempts` | Attempts, outcomes, attempt count | Read only |
| `GET /api/summary` | End-of-journey summary | Read only |

Audit of the surface: every endpoint that appends or changes anything (queries, hypotheses and their sub-actions, consent, challenges, hints, report, transfer start, transfer answer, bootstrap) is `POST`; every `GET` is read only.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system—essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Each property is tagged with its test type: **PBT** (Hypothesis over pure logic, no database), **PBT + integration** (the pure part is property-tested and the database-backed part is covered by a focused example-based integration test), or **Integration** (example-based test against real PostgreSQL, not run under a Hypothesis loop).

### Property 1: Discrepancy equals the sum of Refund_Overcounts (PBT)

For any generated Dataset satisfying the Affected_Order structure rules, the Discrepancy computed from the Python Reference_Computation and a Python model of the fan-out defect equals the sum over all Eligible_Orders of `(order_item_count - 1) * sum(eligible_refund_amounts)` exactly, with zero residual. The seeded Dataset's SQL result is checked by integration (Property 2).

**Validates: Requirements 2.15, 3.6, 3.10**

### Property 2: Dashboard_Logic and reference SQL agree with the Python computations (Integration)

For the seeded Dataset, the Dashboard_Logic SQL's net sales equals the Python-derived dashboard figure, the reference SQL's net sales equals the Python Reference_Computation's net sales, and the gross component of both SQL queries equals the Reference_Computation Gross_Sales exactly, in Minor_Units.

**Validates: Requirements 3.3, 3.7, 3.9, 3.11**

### Property 3: NULL discount is treated as zero in Gross_Sales (PBT)

For any order item list with arbitrary NULL and non-NULL discounts, the Order_Item_Net_Amount computed by the Python cent arithmetic equals the amount computed after replacing every NULL discount with zero.

**Validates: Requirements 3.5, 3.13, 14.5**

### Property 4: Each Distractor contributes zero to the Discrepancy (PBT)

For any generated Dataset and each Distractor category (non-eligible order statuses, non-eligible refund statuses, NULL discounts, refund-free Eligible_Orders, single-item Eligible_Orders with multiple refunds), removing that category's rows from the Dataset changes the Python-computed Discrepancy by exactly zero.

**Validates: Requirements 3.12, 3.13, 3.14**

### Property 5: Safe-Subset validator rejects every prohibited statement shape (PBT)

For any SQL string generated from a prohibited-category template (DML, DDL, permission change, transaction control, filesystem/network function, side-effecting function, non-Case relation, multi-statement, writable CTE, over-length text), the Validator rejects it before execution and names the correct Requirement 4.5 category; for any SQL generated as a valid single read-only SELECT/WITH over only the four Case tables, it accepts it. Real-database denial for each role is covered by integration examples.

**Validates: Requirements 4.3, 4.4, 4.5**

### Property 6: Result truncation is reported honestly (PBT + integration)

For any row sequence of any length, the row-cap function returns exactly `min(n, 500)` rows; when `n > 500` it sets `truncated = true` and `total_row_count = None` (unknown); when `n <= 500` it sets `truncated = false` and `total_row_count = n`. It never fabricates a total. A single integration example confirms that a real 501-row query returns 500 rows with `truncated = true`.

**Validates: Requirements 4.7, 4.8**

### Property 7: Rate limiter enforces a rolling 60-second window (PBT, fake clock)

For any sequence of submissions (valid, unparseable, validator-rejected and over-length alike, at non-decreasing times on an injected fake clock) for one session, an attempt is admitted if and only if fewer than 30 admitted timestamps lie in the half-open window `(t - 60, t]`; admission appends its timestamp; a rate-limited attempt never appends a timestamp and never changes any later admission decision (removing all rate-limited attempts from the sequence leaves every other decision unchanged); the reported `retry_after` equals `ceil(oldest_admitted_timestamp_in_window + 60 - t)` and is at least 1; and attempts by other sessions never affect the outcome. A single small concurrency integration test confirms that concurrent requests from one session, including invalid ones, never exceed 30 admissions, and that limited ones are recorded as `rate_limited` without any PostgreSQL execution.

**Validates: Requirements 4.11**

### Property 8: Every submission produces exactly one Execution_Record with an Audit_Outcome (Integration)

For each execution outcome class (success, error, rejected, timeout, rate-limited) and for transfer submissions, a submission appends exactly one Execution_Record carrying a non-null Audit_Outcome, and no existing record changes.

**Validates: Requirements 4.12, 5.1, 5.3, 7.1, 14.6**

### Property 9: Auditor is deterministic (PBT)

For any query text, auditing it twice yields identical Audit_Outcome, findings, inconclusive rules and unsupported reason.

**Validates: Requirements 7.10**

### Property 10: Auditor outcome precedence holds (PBT)

For any combination of per-rule results (matched / not matched / inconclusive) and any supported or unsupported query, the outcome is `Unsupported` when unparseable or out of scope; otherwise `Findings` whenever any rule matched (inconclusive rules listed alongside); otherwise `Inconclusive` when any rule is inconclusive; otherwise `No_Findings`. For any non-executed submission (over-length, unparseable, validator-rejected) the Audit_Outcome is `Unsupported` with a non-empty reason.

**Validates: Requirements 5.1, 7.1, 7.5, 7.6, 7.7, 7.8, 7.9**

### Property 11: R1, R4 and R5 fire exactly on their positive cases, and R1 grain analysis is join-structure driven (PBT)

For any query generated from a documented positive shape for R1, R4 or R5, the rule is matched; for any query from a documented negative shape, it is not. For R1 specifically: for any aggregate over a measure whose row set joins the measure's owner to a one-to-many or many-to-many relation, R1 matches regardless of the `GROUP BY` keys (including `GROUP BY refund_id`) and regardless of whether refunds were pre-aggregated per order before the join; for any query where each measure is aggregated in its own scope with only many-to-one joins, R1 does not match; and for any query containing a listed inconclusive construct and no unsafe join, R1 is reported Inconclusive.

**Validates: Requirements 7.2, 7.4, 7.6, 14.1**

### Property 12: Dashboard_Logic triggers R1 and the reference SQL does not (PBT / unit)

The literal Dashboard_Logic SQL always yields an R1 finding, and the literal reference SQL never yields an R1 finding.

**Validates: Requirements 7.13, 14.1**

### Property 13: Status changes and revisions never remove prior nodes (PBT + integration)

For any sequence of hypothesis creation, revision and status-change operations on an in-memory repository, every previously created Reasoning_Node remains present and unmodified. An integration example confirms that `UPDATE` and `DELETE` on the reasoning tables are denied for `lab_app`.

**Validates: Requirements 6.4, 6.8**

### Property 14: Supported/Falsified status requires evidence (PBT)

For any attempt to mark a Hypothesis Supported or Falsified with zero linked Execution_Records, the service rejects the action; for any attempt with at least one linked record and an interpretation, it accepts it.

**Validates: Requirements 6.3, 6.9**

### Property 15: Assistance level derivation is monotonic and phase-independent (PBT)

For any sequence of Hint records across the two Phases, each Assistance_Level depends only on its own Phase's records, and appending a record never yields a less strict level (Unaided ≤ Light ≤ Heavy). Generators include sequences landing exactly at 3 Hints and exactly at Tier 2.

**Validates: Requirements 9.6, 9.7, 9.8, 9.9**

### Property 16: Transfer_Assistance_Level is Not_Attempted until the Transfer Phase begins (PBT)

For any records and a Transfer Phase that has not started, the Transfer_Assistance_Level is Not_Attempted and never Unaided or any other level.

**Validates: Requirements 9.7, 9.9, 9.11**

### Property 17: Prosecutor context never exceeds its limits (PBT)

For any Reasoning_Node and linked Execution_Records, the built ProsecutorContext has at most 10 sample rows per execution, contains no Session identifier, and contains no Execution_Record not linked to that node.

**Validates: Requirements 8.8, 8.9**

### Property 18: The AI response validator rejects every non-conforming structured response (PBT)

For any generated structured response (valid JSON, malformed JSON, extra fields, wrong enum values), the validator accepts it only if it matches the strict schema, its `question` ends with `?` and is within the length limit, every `evidence_ref` exists in the ProsecutorContext, and every `audit_finding` ref exists in the stored findings; and for any response that contains SQL-like content, a monetary figure absent from the context, a figure equal to the held Reconciliation or Discrepancy, or an explicit correctness verdict, the validator rejects it and the Prosecutor returns a Fallback_Challenge with a recorded `fallback_reason`. This property tests the validator only. It makes no claim that an accepted question cannot semantically hint at the cause; that residual risk is addressed by the controls in "Layered AI output safety".

**Validates: Requirements 8.10, 8.11, 8.15, 8.20**

### Property 19: No investigation data leaves the system without consent (PBT, spy adapter)

For any session consent history whose current state is declined, withdrawn or not yet granted, and for any state of the feature flag, the Prosecutor never calls the AI adapter and returns a Fallback_Challenge; the ProsecutorContext never contains the Reconciliation, the Discrepancy, the Root_Cause identity or reference results.

**Validates: Requirements 8.2, 8.6, 8.14, 14.7**

### Property 20: Root_Cause_Report validation names every missing item (PBT)

For any report submission missing one or more required items (Hypothesis, cause, explanation, supporting evidence, corrected figure, or any Distractor_Evidence), the evaluation is `rejected_incomplete` and the named missing items exactly equal the actually missing set, including every under-evidenced Distractor.

**Validates: Requirements 10.1, 10.2**

### Property 21: Report outcome is derived exactly from figure and cause (PBT + integration)

For any complete submission, `evaluate_report` returns `matched` iff the corrected figure equals the Reconciliation exactly in Minor_Units and the cause equals the Root_Cause; `figure_mismatch`, `cause_mismatch` or `both_mismatch` otherwise according to which fail; the response of a non-matched outcome never contains the Reconciliation, the Discrepancy or the correct cause. An integration example confirms that one submission appends exactly one `report_submissions` row carrying its outcome (no later `UPDATE`, which the role cannot perform), that the Transfer unlock exists only after a `matched` row, and that a transfer start referencing another session's matched report is rejected by the composite foreign key.

**Validates: Requirements 10.5, 10.6, 10.7, 10.10, 11.1**

### Property 22: Transfer comparison is exact, order-independent and alias-independent (PBT)

For any valid 3-row, 2-column transfer result, permuting row order or renaming column aliases does not change the outcome, and the outcome is `matched` iff every segment's value equals the Reference_Computation's value exactly in Minor_Units with zero tolerance.

**Validates: Requirements 11.6**

### Property 23: Transfer structural defects are always caught (PBT)

For any transfer result with a missing, duplicate or additional segment row, a field count other than two, a non-integer value, or more than 500 rows (truncation), the classification is `structural_mismatch` with the structural issue named, and no value comparison is attempted.

**Validates: Requirements 11.4, 11.7**

### Property 24: Transfer mismatch never reveals correct values (PBT)

For any non-matching transfer result, the response identifies only which Customer_Segments differ and never includes a correct per-segment value or corrected SQL.

**Validates: Requirements 11.8**

### Property 25: Session identifiers are high entropy and sessions are isolated (PBT + integration)

For any generated token, it is at least 256 bits, stored only as a SHA-256 hash, and the hash lookup resolves only the exact token. Integration examples confirm that requests authenticated by one session cannot read or reference another session's records (non-owned and nonexistent ids give identical 404 responses), and that composite foreign keys reject cross-session references for evidence links, challenges, report evidence and transfer attempts.

**Validates: Requirements 12.2, 12.4**

### Property 26: R2 and R3 fire only on actual eligibility predicates (PBT)

For any generated aggregate query: a top-level `AND` conjunct `status = 'Completed'` (or single-element `IN ('Completed')`) on the correct relation in the aggregating scope, in a `WHERE`, `INNER JOIN ... ON`, a `LEFT JOIN ... ON` for the null-supplying side, or a conditional-aggregation `CASE`, suppresses R2/R3; for any query with no status predicate, a predicate admitting other statuses (`<>`, `NOT IN`, wider `IN`, `IS NOT NULL`), a filter on the wrong relation, or a preserved-side filter only in a `LEFT JOIN ... ON`, R2/R3 matches; for any query whose predicate is inside `OR`/`NOT`, uses functions/casts/`LIKE`, compares to a non-literal or subquery, or sits in an unresolvable outer scope, and no satisfying predicate exists, the rule is Inconclusive.

**Validates: Requirements 7.2, 7.4, 7.6, 14.1**

### Property 27: Transfer outcome classification covers every attempt (PBT + integration)

For any combination of execution outcome and result shape, `classify_transfer` returns exactly one of `rejected`, `rate_limited`, `execution_error`, `timeout`, `structural_mismatch`, `value_mismatch`, `matched`. An integration example confirms that each transfer submission appends one Execution_Record and one `transfer_attempts` row in one transaction, that the attempt count equals the number of rows regardless of outcome, and that a submission before the Transfer Phase starts is refused.

**Validates: Requirements 11.5, 11.11, 11.13**

**Property reflection notes.** A standalone "truncation flag set" property is folded into Property 6. "Rejected submissions are still recorded" is folded into Property 8. Hint-boundary checks are generator edge cases of Property 15. The Transfer unlock check is folded into Property 21 because it derives from the same `matched` row.

## Error Handling

- **Validation rejections** return `{category, message}` with fixed per-category message templates, never a raw SQL error or AST dump.
- **Postgres execution errors** map by SQLSTATE class to learner-safe text. Only `SQLSTATE`, `MESSAGE_PRIMARY` and `MESSAGE_DETAIL` are forwarded, never `CONTEXT` or server-internal fields (Requirement 4.10).
- **Timeouts** (`57014`) are a distinct outcome with copy stating that no partial result is shown (4.6).
- **Truncation.** At most 501 rows are fetched. A 501st row yields 500 rows, `truncated = true` and "total unknown". There is no secondary count query (4.7, 4.8).
- **Rate limiting** returns `retry_after_s` (rounded up to whole seconds) from the oldest admitted attempt in the window (4.11). Every submission that reaches the endpoint is counted, valid or not; a rate-limited submission is recorded as `rate_limited`, is never executed and is not added to the window.
- **Over-length text** (more than `MAX_QUERY_CHARS`) that is admitted by the limiter is recorded as `rejected` with Audit_Outcome `Unsupported`; if rate-limited it is recorded as `rate_limited` with Audit_Outcome `Unsupported`. Request bodies above the hard transport limit (design default 100,000 bytes) are refused by the HTTP layer with `413` before the endpoint handler, are not counted by the limiter and are not recorded; this is the only submission path that bypasses the Query_History and is flagged in Open Technical Decisions.
- **Cross-session and unknown ids** return an identical `404`.
- **CSRF failures** (missing header, bad Origin, wrong content type) return `403` with a generic message and change nothing.
- **AI failures** never surface as errors: they return a Fallback_Challenge with a recorded `fallback_reason`.
- **Report and transfer writes** are single transactions; a failure leaves no partial rows. A database failure returns a generic `503` and leaves existing Session data intact (Requirement 14.11).
- **Logging** never writes query text and a Session identifier in the same entry, and never logs cookie tokens (12.6, 14.12). The write path logs `{session_ref, outcome, duration_ms, sqlstate?}` where `session_ref` is a truncated hash of the internal id; query text lives only in `app.execution_records`.
- **Case data unavailable at startup** fails health checks and serves a generic 503 page; stored Session rows are unaffected.
- **Residual risks accepted for the MVP:** (1) the in-process rate limiter and Reconciliation cache assume exactly one worker in one replica; scale-out requires a shared store; the limiter state is lost on restart, which briefly resets budgets; (2) every endpoint submission is rate-limited, but requests refused with `413` before the handler are not counted, so that path relies on the transport cap and host-level protections; (3) AI output controls reduce but do not eliminate semantic hints (see Prosecutor); (4) no single layer for SQL safety is load-bearing: the Validator rejects structurally, the role has no write grants, the transaction is read-only, and the statement timeout bounds runtime.

## Testing Strategy

The strategy separates pure logic, tested with Hypothesis, from database behaviour, tested with focused example-based integration tests. The database is **not** exercised inside Hypothesis loops.

**Property-based tests (Hypothesis, at least 100 iterations each, pure logic only; one test per property marked PBT).** Targets: Validator and Auditor on generated SQL/ASTs (template-based generators that fill in fragments, because arbitrary text mostly fails to parse and adds no coverage); level derivation; transfer classification and comparison; report evaluation; Prosecutor context builder; AI response validator; rate limiter with an injected fake clock; row-cap function; Dataset generator invariants and the Python Reference_Computation; Minor_Units arithmetic. Services that need persistence are tested against in-memory fake repositories in these tests. Each test carries a tag comment `Feature: sql-investigation-lab, Property N: <property text>`.

**Integration tests (pytest + real PostgreSQL in Docker via testcontainers or docker-compose; example-based, one run per case):**
- Role grants and denied operations per role (`lab_learner_ro`: no `app` access, no `CREATE`/`TEMP`, no writes; `lab_app`: no `UPDATE`/`DELETE` except `sessions.last_active_at`, no `case_data`; `lab_reference_ro`: read only; `lab_maintenance`: only the purge function).
- Read-only transaction enforcement (a write attempt through the learner pool fails).
- 5-second statement timeout (a real `pg_sleep`-free long query or a cross join times out; no partial rows).
- 501-row truncation (500 returned, `truncated = true`, total unknown).
- Append-only enforcement (`UPDATE`/`DELETE` on each append-only table denied for `lab_app`).
- Composite-FK session isolation (cross-session references rejected; non-owned ids return the same 404 as nonexistent ids).
- A single small concurrency test: concurrent submissions from one session, including invalid ones (unparseable, validator-rejected, over-length), never exceed 30 admissions in the window; limited submissions are recorded as `rate_limited` and make no PostgreSQL execution.
- Dashboard_Logic SQL executes and equals the Python-derived dashboard figure; the reference SQL equals the Python Reference_Computation; the gross component of both equals the Reference_Computation Gross_Sales; the invariant checker passes on the seeded Dataset.
- Execution_Record plus Audit_Outcome appended for every outcome class, including rejected and rate-limited.
- Report submission writes one row with its outcome; transfer start requires a matched report of the same session; transfer attempt plus Execution_Record are atomic.
- Retention purge: the `lab_maintenance` role can execute the purge function, which deletes sessions idle for more than 30 days with all owned rows, and can do nothing else.
- Alembic migrations apply cleanly to a fresh database under `lab_migrator`.

**Security tests:** a fixed corpus of injection and privilege-escalation attempts (writable CTEs, `COPY ... TO PROGRAM`, `SET ROLE`, `dblink`, `search_path` tricks, references to nonexistent or system schemas), each asserted rejected by the Validator and, with the Validator bypassed in a test harness, denied by PostgreSQL. CSRF tests: missing custom header, wrong Origin, wrong content type, and `GET` requests asserted free of side effects.

**Frontend tests (Vitest + React Testing Library, TypeScript):** component tests for each stage, keyboard-navigation tests, and API-contract tests against mocked responses (msw) for each result outcome.

**End-to-end smoke test (Playwright, one journey):** brief → hypothesis → query → audit finding → challenge → falsify/revise → report (mismatch then match) → transfer start → transfer submit, against a docker-compose stack.

**CI gate:** the invariant checker and the Dashboard_Logic R1 / reference-SQL no-R1 fixtures run on every build and block merge on failure.

**Property-to-test mapping.**

| Test type | Properties |
|---|---|
| PBT only | 1, 3, 4, 5, 9, 10, 11, 12, 14, 15, 16, 17, 18, 19, 20, 22, 23, 24, 26 |
| PBT + integration | 6, 7, 13, 21, 25, 27 |
| Integration only | 2, 8 |

Property-based testing applies to this feature because the Validator, Auditor, comparisons and derivations are pure functions with large input spaces; the database, role and cookie behaviour is deliberately left to example-based tests.

## Deployment Considerations

- **Containers.** Two application images: `backend` (FastAPI) and `frontend` (static build served same-origin, either by the backend or by a reverse proxy that routes `/api` to the backend on the same origin). `docker-compose.yml` for local dev adds `postgres`. Production targets a single container host (Render/Fly.io/Railway) with a managed PostgreSQL add-on.
- **Single worker, single replica.** The backend runs `uvicorn --workers 1` (no process manager spawning extra workers) as **exactly one replica**, with autoscaling disabled. This is a correctness requirement for the rate limiter and the in-process Reconciliation cache, not only a cost choice.
- **Role credentials.** The runtime container receives `DB_URL_APP`, `DB_URL_LEARNER_RO` and `DB_URL_REFERENCE_RO` (and `DB_URL_MAINTENANCE` for the purge job) from environment variables or a secrets manager. It never receives `DB_URL_MIGRATOR`.
- **Migrations.** Alembic migrations, role bootstrap and the Dataset seed run as a release-phase step under `lab_migrator`, before the new backend version starts serving traffic and only at deploy time. The seed is guarded ("seed if empty") so redeploys do not duplicate Case data.
- **Role provisioning.** The bootstrap SQL (roles, `REVOKE`s, grants, the purge function) is reviewed as carefully as application code because it is the actual security boundary.
- **Configuration.** Secrets and settings only via environment: database URLs, `APP_ENV`, `ALLOWED_ORIGINS`, `AI_PROSECUTOR_ENABLED` (default `false`), the AI provider key placeholder, `MAX_QUERY_CHARS`. `.env.example` lists keys without values.
- **AI flag.** `AI_PROSECUTOR_ENABLED=false` in every environment until the Requirement 8.19 assessment is documented and approved.
- **Health checks.** `/healthz` checks database connectivity (through the reference pool) and that the Reference_Computation cache is warm.
- **Retention purge job.** Runs daily (host scheduled job or in-process scheduler) as `lab_maintenance`, calling `app.purge_inactive_sessions(now() - interval '30 days')`.
- **Scale-out note.** Moving to more than one worker or replica requires first replacing the in-process rate limiter and cache with a shared store.

## AI Provider Data-Use and Retention Assessment Checklist (Launch Gate)

Per Requirement 8.19, AI Prosecutor functionality stays behind `AI_PROSECUTOR_ENABLED` until the project owner has approved a written assessment of the selected AI_Provider covering at minimum:

- **Training use.** Does the provider train on submitted content, and is a contractual no-training guarantee available and enabled?
- **Retention period.** How long are prompts and responses retained, as documented in the provider's terms?
- **Zero-retention options.** Is a zero-data-retention mode available and feasible?
- **Region.** Where is data processed and stored, and does that satisfy data-residency expectations?
- **Sub-processors.** Which named sub-processors receive the data, and what are their policies?
- **Deletion.** Is there a documented, exercisable deletion mechanism and what is its turnaround?
- **Security certifications.** Does the provider hold relevant certifications (for example SOC 2 Type II, ISO 27001) covering the service tier actually used?
- **Output review.** Owner review of sampled challenges against the residual-risk list in "Layered AI output safety".

No AI_Provider has been selected. Selection and sign-off are a launch gate, not a design decision.

## Frontend

**Stack.** React with **TypeScript** (strict mode), built with Vite. API request/response types are declared once in TypeScript and shared by the React Query hooks, the msw mocks and the component tests.

**Screens/Stages**, one route each, matching the Stage enum: Brief, Hypothesise, Investigate (query editor, history and schema panel), Challenge, Report, Transfer, plus a persistent Stage indicator showing unlocked stages (Requirements 13.2, 13.3). Opening the Transfer screen calls `POST /api/transfer/start` once, after the learner confirms; the SPA never triggers state changes from a `GET`.

**Editor.** CodeMirror 6 with the SQL language package, a read-only schema reference panel alongside, a "Run" button, and Ctrl/Cmd+Enter. Truncated results display "Showing first 500 rows. Total row count unknown."

**Reasoning graph.** React Flow with nodes labelled by type and status and a side panel for a selected node's Evidence_Links (Requirement 6.7).

**State management.** React Query for all server-derived state, with invalidation after each mutating `POST`. Minimal local state for in-progress form fields. Every mutating request sends `Content-Type: application/json` and `X-Tobstack-CSRF: 1`.

**Accessibility (Requirement 15):** native interactive elements or full keyboard semantics for custom ones (React Flow nodes get `role="button"` with Enter/Space); a visible `:focus-visible` ring; a label for every control; WCAG AA contrast with status shown by text as well as colour; errors rendered as text saying what happened and what to do next. Target browsers: current desktop Chrome and Firefox, desktop/laptop primary and tablet secondary.

## Open Technical Decisions

AI provider selection and its data-use and retention assessment remain a **launch gate** (Requirement 8.19), not a design decision. Previously open items on the row-count strategy (fetch 501, total unknown, no secondary count) and rate-limiter persistence (in-process sliding window, one worker, one replica) are resolved in this revision, as is the rate-limiter counting rule (every submission reaching the query endpoint counts, valid or not; limited attempts are recorded and do not extend the window). The items below need user approval.

1. **Maximum query text length.** Options: 5,000 characters, 20,000 characters, 100,000 characters. Recommendation: **20,000** characters, with admitted over-length text recorded as `rejected` / `Unsupported` (or `rate_limited` / `Unsupported` when limited), plus a 100,000-byte transport cap that returns `413` without recording. The Case needs only short queries, and the cap bounds parser and audit cost.
2. **Cross-site request protection.** Options: custom header plus Origin check, or double-submit token. Recommendation: **custom header `X-Tobstack-CSRF` plus Origin/Referer allowlist and JSON content type**, because the deployment is same-origin with no CORS and `SameSite=Lax` cookies. A double-submit token adds state without extra protection here.
3. **Session isolation mechanism.** Options: composite foreign keys with session-scoped repositories, or additionally Postgres row-level security. Recommendation: **composite foreign keys and scoped repositories, no RLS for the MVP**, with cross-session integration tests; revisit RLS if the API surface grows or a second service reads `app`.
4. **Hint content authorship.** The mechanism and data shape are specified; the curated text per Phase, Stage and tier is content work. Recommendation: the project owner or case author writes it, reviewed against Requirement 9.13 (no figures or completed SQL in any Hint).
