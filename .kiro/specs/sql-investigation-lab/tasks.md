# Implementation Plan: SQL Investigation Lab

## Overview

Implementation follows the design: a FastAPI backend (Python, one Uvicorn worker, one replica), a React + TypeScript + Vite SPA, and one PostgreSQL instance with `case_data` and `app` schemas and five disjoint roles. Work proceeds from database setup, to the fixed Case (dataset, reference, Dashboard_Logic), to the pure-logic safety components (validator, auditor), to execution and persistence, to sessions, and then to an early **Playable vertical slice** (minimal API plus minimal UI: inspect the incident, submit SQL, see real results and audit feedback, see history). Each later domain service group (reasoning graph, hints, consent and prosecutor, report, transfer) adds its own endpoints and UI panels immediately after its service, extending the existing app incrementally.

Backend lives under `backend/`, frontend under `frontend/`, e2e under `e2e/`.

Decisions adopted:

- **Rate limiting (aligned with design.md).** Every SQL submission that reaches the query endpoint is presented to the per-Session limiter, whether it is valid, unparseable, rejected by the Validator or over-length. Only ADMITTED attempts append their timestamp to the rolling 60-second window, so the first 30 admitted attempts occupy it. A rate-limited attempt is recorded as an Execution_Record with outcome `rate_limited` and `retry_after` computed from the oldest admitted timestamp, never executes against PostgreSQL, and does not enter or extend the window. Every submission reaching the query endpoint is recorded as an Execution_Record (success, error, rejected, over-length, unparseable, timeout, rate_limited). A rate-limited submission that is within the length cap and parseable is audited (validator rejection gives `Unsupported`); unparseable and over-length submissions receive `Unsupported`. design.md and tasks.md agree on this behaviour.
- **Executor order of operations.** Limiter admission (under the per-session lock) → length check → parse and validate → audit → execute only if valid and admitted → append the Execution_Record. For a limited attempt: audit if within `MAX_QUERY_CHARS` and parseable (validator rejection → `Unsupported`), otherwise `Unsupported`; append the Execution_Record with outcome `rate_limited` and no execution.
- **Transport cap.** The 100,000-byte request body cap (HTTP 413, enforced by the HTTP layer before the endpoint handler runs, as in design.md) is outside the query endpoint and the limiter: it is neither counted nor recorded. `MAX_QUERY_CHARS` = 20,000 (over-length text that reaches the handler is counted, recorded as `rejected` and audited `Unsupported`).
- **Transfer Phase start has one source.** The append-only `app.transfer_starts` table is authoritative. There is no `sessions.transfer_phase_started_at` or equivalent column. "Transfer Phase started" and the `Not_Attempted` Transfer_Assistance_Level are derived solely from the existence of the session's `transfer_starts` row. `sessions.last_active_at` is the only mutable column in the `app` schema. design.md's DDL does not reference a sessions column for this, so no conflict arises.
- **transfer_starts column names.** The migration uses `(session_id, report_submission_id, report_outcome)` as requested. design.md names these `matched_report_id` and `matched_outcome`; tasks.md follows the user's naming and the schema semantics are identical.
- Cross-site protection via `X-Tobstack-CSRF: 1` header plus Origin/Referer allowlist plus `application/json` content type; session isolation via composite foreign keys and session-scoped repositories (no RLS); hint wording is drafted during implementation as curated static content and flagged for user review against Requirement 9.13; no AI provider is selected, so only the provider-neutral adapter, a fake adapter for tests, and the `AI_PROSECUTOR_ENABLED=false` default are implemented.
- Deterministic tests (database grants, dataset invariants, SQL safety, auditor fixtures, execution limits, session isolation, report and transfer comparison, and the Playwright journeys) are mandatory. Only additional Hypothesis property-based permutation tests are optional (`*`).

## Tasks

- [x] 1. Project scaffolding, database roles and migrations
  - [x] 1.1 Scaffold repository, configuration and Docker Compose
    - Create `backend/` (FastAPI app package, pytest + Hypothesis config, pinned SQLGlot and Psycopg 3), `frontend/` (Vite React TypeScript strict, Vitest + React Testing Library), `e2e/` (Playwright), `docker-compose.yml` with `postgres:16-alpine`, `.env.example` with no values
    - Implement typed settings loaded from environment: the five DB URLs, `APP_ENV`, `ALLOWED_ORIGINS`, `AI_PROSECUTOR_ENABLED` (default false), `MAX_QUERY_CHARS` (default 20000), transport body cap (100,000 bytes)
    - Never log secrets; the runtime config must not require `DB_URL_MIGRATOR`
    - _Requirements: 12.3, 8.19, 4.10_

  - [x] 1.2 Provision roles and grants
    - Bootstrap SQL for `lab_migrator`, `lab_app`, `lab_learner_ro`, `lab_reference_ro`, `lab_maintenance` with the REVOKE/GRANT set, role-level `search_path`, read-only default and connection limit from the design
    - `lab_app`: SELECT and INSERT on `app` tables, UPDATE only on `app.sessions(last_active_at)`, no DELETE anywhere
    - _Requirements: 4.3, 5.3, 6.8, 9.5, 10.10, 12.1, 12.4, 14.6_

  - [x] 1.3 Write Alembic migrations for `case_data` and `app`
    - `case_data` DDL (customers, orders, order_items, refunds) per the design, no write grants to any runtime role
    - `app.sessions`: internal `id uuid` PRIMARY KEY (target of every `session_id` foreign key), separate `token_hash bytea NOT NULL UNIQUE` holding the SHA-256 of the browser session token (the plaintext token is never stored), `created_at`, and `last_active_at` as the only mutable column, updatable via the column-level grant to `lab_app`
    - All other `app` tables from the design with `session_id` FKs, composite `(session_id, id)` FKs, CHECK constraints and `UNIQUE (session_id, id)`; no `transfer_phase_started_at` or similar column on `sessions`
    - `app.report_submissions` with `UNIQUE (session_id, id, outcome)`; `app.transfer_starts` with columns `(session_id, report_submission_id, report_outcome)`, `CHECK (report_outcome = 'matched')`, composite FK `(session_id, report_submission_id, report_outcome)` REFERENCES `report_submissions (session_id, id, outcome)`, and `UNIQUE (session_id)` (idempotent single start); `transfer_attempts` per the design
    - `app.purge_inactive_sessions(timestamptz)` as SECURITY DEFINER with pinned `search_path`, EXECUTE granted only to `lab_maintenance`
    - _Requirements: 2.14, 4.3, 5.3, 6.8, 9.5, 9.7, 10.10, 11.1, 12.1, 12.2, 12.4, 12.5, 14.6_

  - [x] 1.4 Write integration tests for roles, grants and migrations
    - Pytest + real PostgreSQL: each role's allowed and denied operations; `lab_app` denied UPDATE and DELETE on every table except UPDATE of `sessions.last_active_at`; learner role has no `app` access, no CREATE or TEMP, writes fail in a read-only transaction; `lab_reference_ro` read only; `lab_maintenance` can only execute the purge function
    - Migrations apply cleanly to a fresh database; `sessions` has `id` PK, `token_hash` NOT NULL UNIQUE and no transfer-start column
    - _Requirements: 4.3, 5.3, 9.5, 12.2, 12.4, 14.2, 14.6_

  - [x] 1.5 Write integration tests for transfer_starts integrity
    - Inserting a `transfer_starts` row that references a non-matched report fails; referencing another session's matched report fails; referencing a matched report of the same session succeeds; a second `transfer_starts` row for the same session fails (`UNIQUE (session_id)`); `report_outcome <> 'matched'` fails the CHECK
    - _Requirements: 11.1, 12.4, 14.9_

- [x] 2. Dataset, reference computation and Dashboard_Logic
  - [x] 2.1 Implement the deterministic dataset generator and seed step
    - Seeded generator constructing rows to satisfy every Requirement 2 condition per segment (affected and eligible orders, multi-refund, refund-free multi-item, single-item multi-refund, all statuses, NULL and non-NULL discounts including on Affected_Orders, at least two Affected_Orders with no single one equal to the Discrepancy)
    - Seed-if-empty step run under `lab_migrator` in the release job
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.10, 2.11, 2.12, 2.13, 2.14, 2.15_

  - [x] 2.2 Implement Minor_Units arithmetic and the Python Reference_Computation
    - Pure `reference_computation(CaseSnapshot) -> ReferenceResult` (gross, refund total, net, per-segment net revenue) independent of Dashboard_Logic, no hardcoded figures
    - Pure Python model of the fan-out defect for the dashboard figure and Refund_Overcount
    - _Requirements: 3.5, 3.6, 3.7, 3.8, 3.15, 11.3, 11.9_

  - [x] 2.3 Add Dashboard_Logic SQL and independent reference SQL modules
    - Store both queries from the design as fixed, schema-qualified SQL constants with explanatory comments
    - _Requirements: 3.2, 3.3, 3.4, 3.5, 3.7_

  - [x] 2.4 Implement the invariant checker, reference cache and reveal gating
    - Invariants: every order has an item, per-segment eligible and affected orders, NULL discounts present, Discrepancy residual zero, gross equality, reference SQL equals Python, Distractor contributions zero, Affected_Order overcount rules
    - Compute Reconciliation and Discrepancy at startup via `lab_reference_ro` into an in-process cache; expose them only through a function that requires a matched report; fail boot and CI on violation
    - _Requirements: 3.1, 3.6, 3.9, 3.10, 3.11, 3.13, 1.3, 10.7, 14.3, 14.4, 14.5_

  - [x] 2.5 Write dataset invariant tests
    - Deterministic tests against the seeded database for each Requirement 2 condition (including 2.4 every order has an item, 2.12 NULL and non-NULL discounts including on Affected_Orders, 2.15 two or more Affected_Orders with no single overcount equal to the Discrepancy), the Discrepancy formula with residual exactly zero, Dashboard_Logic Gross_Sales equal to Reference_Computation Gross_Sales, and zero contribution from each Distractor including NULL discount handling
    - _Requirements: 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9, 2.10, 2.11, 2.12, 2.13, 2.14, 2.15, 3.6, 3.10, 3.11, 3.13, 14.3, 14.4, 14.5_

  - [x] 2.6 Write integration test that both SQL queries run and agree with Python
    - **Property 2: Dashboard_Logic and reference SQL agree with the Python computations**
    - Run both queries on the seeded database: Dashboard_Logic equals the Python dashboard figure, reference SQL equals the Python Reference_Computation net sales, gross components equal Gross_Sales
    - **Validates: Requirements 3.3, 3.7, 3.9, 3.11**

  - [ ]* 2.7 Write property test for Discrepancy equals sum of Refund_Overcounts
    - **Property 1: Discrepancy equals the sum of Refund_Overcounts**
    - **Validates: Requirements 2.15, 3.6, 3.10**

  - [ ]* 2.8 Write property test for NULL discount handling
    - **Property 3: NULL discount is treated as zero in Gross_Sales**
    - **Validates: Requirements 3.5, 3.13, 14.5**

  - [ ]* 2.9 Write property test for Distractor contributions
    - **Property 4: Each Distractor contributes zero to the Discrepancy**
    - **Validates: Requirements 3.12, 3.13, 3.14**

- [x] 3. Checkpoint - dataset and reference
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Safe-subset validator and Auditor
  - [x] 4.1 Implement the Safe-Subset Validator
    - SQLGlot postgres AST checks: length, parse, single statement, root type, table scope (CTEs and aliases resolved), function allowlist and denylist, no non-SELECT node anywhere (writable CTEs)
    - Return `ValidationResult` with fixed category names from Requirement 4.5 and fixed message templates
    - _Requirements: 4.3, 4.4, 4.5, 4.10_

  - [x] 4.2 Implement Auditor core, scope analysis and outcome precedence
    - `AuditResult`, `AuditOutcome`, rule registry (one module per rule group), scope-by-scope relation resolution, uniqueness keys, join classification, precedence (Unsupported, Findings, Inconclusive, No_Findings), the fixed No_Findings notice, Unsupported results for unparseable and over-length submissions
    - Pure and deterministic, no AI or external service
    - _Requirements: 7.1, 7.3, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.11, 7.12_

  - [x] 4.3 Implement rule R1 fan-out aggregation
    - Owner-grain analysis independent of GROUP BY, pre-aggregated-then-joined handling, safe patterns (own-scope aggregation, COUNT DISTINCT on owner key, semi-joins), Inconclusive constructs
    - _Requirements: 7.2, 7.4, 7.6, 7.13_

  - [x] 4.4 Implement rules R2 and R3 eligibility-status predicates
    - Candidate predicate collection (WHERE, INNER JOIN ON, null-supplying LEFT JOIN ON, conditional CASE), Satisfied / Admits-other / Wrong-place / Unresolvable classification
    - _Requirements: 7.2, 7.4, 7.6_

  - [x] 4.5 Implement rules R4 and R5
    - R4 NULL-sensitive use of `discount_minor_units` without NULL handling; R5 inner or comma join to refunds in order-level or customer-level totals
    - _Requirements: 7.2, 7.4, 7.6_

  - [x] 4.6 Write SQL safety tests for the validator
    - Deterministic corpus with at least one example per prohibited category in Requirement 4.5 (data modification, schema change, permission change, transaction or session control, filesystem access, external or network access, side-effecting functions, non-Case data or system metadata, multiple statements, writable CTE, over-length text), each rejected before execution with the correct category; valid read-only SELECT and WITH queries over the four Case tables accepted
    - _Requirements: 4.3, 4.4, 4.5, 14.2_

  - [x] 4.7 Write auditor rule fixtures
    - Deterministic positive and negative fixture for each of R1 to R5 (including R2/R3 predicate classes and R1 pre-aggregation-then-join), outcome precedence (Findings over Inconclusive over No_Findings), Unsupported (unparseable, over-length, out-of-scope), Inconclusive naming each rule, the No_Findings notice, determinism on repeated input, the literal Dashboard_Logic SQL yielding an R1 finding and the literal reference SQL yielding none
    - _Requirements: 7.2, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10, 7.13, 14.1_

  - [ ]* 4.8 Write property test for the validator
    - **Property 5: Safe-Subset validator rejects every prohibited statement shape**
    - Template-based generators for each prohibited category and for valid read-only queries
    - **Validates: Requirements 4.3, 4.4, 4.5**

  - [ ]* 4.9 Write property tests for Auditor determinism and precedence
    - **Property 9: Auditor is deterministic**
    - **Property 10: Auditor outcome precedence holds**
    - **Validates: Requirements 5.1, 7.1, 7.5, 7.6, 7.7, 7.8, 7.9, 7.10**

  - [ ]* 4.10 Write property tests for R1, R4, R5 and the Dashboard_Logic
    - **Property 11: R1, R4 and R5 fire exactly on their positive cases, and R1 grain analysis is join-structure driven**
    - **Property 12: Dashboard_Logic triggers R1 and the reference SQL does not**
    - **Validates: Requirements 7.2, 7.4, 7.6, 7.13, 14.1**

  - [ ]* 4.11 Write property test for R2 and R3
    - **Property 26: R2 and R3 fire only on actual eligibility predicates**
    - **Validates: Requirements 7.2, 7.4, 7.6, 14.1**

- [x] 5. Checkpoint - validator and auditor
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Query execution, rate limiting and Execution_Record persistence
  - [x] 6.1 Implement the sliding-window rate limiter
    - Per-session rolling 60-second window, limit 30, injectable monotonic clock, per-session lock held only across the check-and-append and never across database I/O
    - Every submission that reaches the query endpoint is checked by the limiter (valid, unparseable, validator-rejected and over-length alike); only ADMITTED attempts append their timestamp, so the first 30 admitted attempts occupy the window; when 30 admitted timestamps lie in the window the attempt is limited, nothing is appended, and the window is not extended; `retry_after` is computed from the oldest admitted timestamp in the window and rounded up to at least 1; periodic sweep of empty sessions
    - The 100,000-byte transport cap (HTTP 413) is outside the limiter and is neither counted nor recorded
    - _Requirements: 4.11_

  - [x] 6.2 Implement row-cap and error-sanitisation functions
    - Pure row cap (keep 500, `truncated`, `total_row_count=None` when more than 500); SQLSTATE-to-learner-text mapping forwarding only SQLSTATE, primary message and detail
    - _Requirements: 4.6, 4.7, 4.8, 4.9, 4.10_

  - [x] 6.3 Implement the Query Executor and Execution_Record persistence
    - Order of operations: limiter admission (under the per-session lock) → length check → parse and validate → audit → execute only if valid and admitted → append the Execution_Record
    - Limited attempts: audit if within `MAX_QUERY_CHARS` and parseable (validator rejection → `Unsupported`), otherwise `Unsupported`; append the Execution_Record with outcome `rate_limited` and `retry_after`, with no database execution
    - Execute on the `lab_learner_ro` pool with read-only transaction, statement (5 s), lock and idle timeouts, pinned `search_path`, server-side cursor, `fetchmany(501)`, 57014 mapped to timeout with no partial rows
    - Every submission that reaches the endpoint appends exactly one Execution_Record with its Audit_Outcome in a single `lab_app` transaction, for every outcome (success, error, rejected including over-length and unparseable, timeout, rate_limited); transfer context also appends the attempt in the same transaction (hook point used by task 17.1)
    - No query text together with a session identifier in logs
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.6, 4.7, 4.8, 4.9, 4.10, 4.11, 4.12, 5.1, 5.2, 5.3, 5.5, 5.6, 7.1, 14.12_

  - [x] 6.4 Write rate limiter tests with a fake clock
    - Deterministic: admitted attempts 1 to 30 within the window pass the limiter and the 31st is limited; invalid, unparseable, validator-rejected and over-length attempts are presented to the limiter and, when admitted, count toward the 30; limited attempts append no timestamp and do not extend the window (a learner who waits `retry_after` seconds is admitted again however many attempts were refused meanwhile); the window rolls (an admitted attempt older than 60 seconds stops counting); `retry_after` is computed from the oldest admitted timestamp (rounded-up time until it leaves the window) and is at least 1; sessions are independent; the 413 transport-cap path never reaches the limiter
    - _Requirements: 4.11, 4.12_

  - [x] 6.5 Write row-cap and error-sanitisation tests
    - Deterministic: 0, 500 and 501 row inputs (500 returns exact total; 501 returns 500 rows, `truncated = true`, total unknown), no fabricated total, SQLSTATE mapping forwards only permitted fields and never leaks CONTEXT, hostnames, paths or stack traces
    - _Requirements: 4.7, 4.8, 4.9, 4.10_

  - [x] 6.6 Write integration tests for execution limits and persistence
    - **Property 8: Every submission produces exactly one Execution_Record with an Audit_Outcome**
    - Real PostgreSQL: 5-second timeout with no partial rows; read-only enforcement; real 501-row query returns 500 rows with `truncated = true` and total unknown; concurrent or rapid submissions from one session, including invalid, unparseable and over-length ones, never exceed 30 admissions in the window; the 31st admission attempt is `rate_limited`, is recorded with `retry_after`, does not enter or extend the window, and no PostgreSQL execution occurs for it (verified via the learner pool's statement counter or a spy); a parseable rate-limited submission stores its deterministic Audit_Outcome and an unparseable or over-length one stores `Unsupported`; one Execution_Record per submission for every outcome class; rerun creates a new record and retains the original; no record is modified or deleted by `lab_app`
    - **Validates: Requirements 4.6, 4.7, 4.11, 4.12, 5.1, 5.3, 5.6, 7.1, 14.6**

  - [x] 6.7 Write database-level SQL safety tests
    - With the Validator bypassed in a test harness, each prohibited category (writable CTE, `COPY ... TO PROGRAM`, `SET ROLE`, `dblink`, `search_path` tricks, system schemas, DML, DDL, GRANT) is denied by PostgreSQL through the learner pool; verify no data, schema or permission change afterwards; with the Validator enabled the same corpus is rejected before execution
    - _Requirements: 4.3, 4.4, 4.5, 4.10, 14.2_

  - [ ]* 6.8 Write property test for the rate limiter
    - **Property 7: Rate limiter enforces a rolling 60-second window**
    - Fake clock, non-decreasing offsets, mixed valid and invalid submissions all presented to the limiter; an attempt is admitted iff fewer than 30 admitted timestamps lie in `(t - 60, t]`; only admitted attempts append a timestamp; removing all limited attempts leaves every other decision unchanged; `retry_after` equals `ceil(oldest admitted + 60 - t)`; session independence
    - **Validates: Requirements 4.11**

  - [ ]* 6.9 Write property test for result truncation
    - **Property 6: Result truncation is reported honestly**
    - **Validates: Requirements 4.7, 4.8**

- [x] 7. Checkpoint - execution layer
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Sessions, cookies and cross-site protection
  - [x] 8.1 Implement the Session Service, token and cookie handling
    - 256-bit token, only its SHA-256 stored in `sessions.token_hash`, `sessions.id` used for all internal references and never sent to the browser, `__Host-tobstack_session` cookie (HttpOnly, Secure, SameSite=Lax, Path=/, sliding 30-day Max-Age), dev exception only under `APP_ENV=dev`, refuse non-Secure cookie in production, `last_active_at` touched at most once a minute on non-GET and bootstrap, new-session notice for missing or invalid token
    - Session-scoped repository base requiring `session_id`, identical 404 for non-owned and nonexistent ids
    - Transfer Phase started is read from the existence of the session's `transfer_starts` row, never from a sessions column
    - _Requirements: 1.1, 1.7, 12.1, 12.2, 12.3, 12.4, 12.7_

  - [x] 8.2 Implement CSRF and Origin middleware and the app factory
    - For POST, PUT, PATCH, DELETE require JSON content type, allowlisted Origin (or Referer) and `X-Tobstack-CSRF: 1`; no CORS; 100,000-byte transport cap returning 413 unrecorded; generic 403 and 503 responses without internals
    - _Requirements: 4.10, 12.4, 14.11_

  - [x] 8.3 Implement the retention purge job
    - Entry point running as `lab_maintenance` calling `app.purge_inactive_sessions(now() - interval '30 days')`, plus a scheduler hook
    - _Requirements: 12.5_

  - [x] 8.4 Write session isolation tests
    - Deterministic integration tests: composite FKs reject cross-session references for evidence links, challenges, report evidence, report hypotheses, transfer attempts and transfer starts; a scoped repository lookup of another session's id and of a nonexistent id return indistinguishable 404 results (same body and status); purge deletes only sessions idle for more than 30 days and cascades to all owned rows; token stored only as a SHA-256 hash
    - _Requirements: 12.2, 12.4, 12.5, 14.6_

  - [x] 8.5 Write tests for CSRF and cross-site protections
    - Missing header, wrong Origin, wrong content type rejected with no state change; GET endpoints free of side effects
    - _Requirements: 12.4, 14.2_

  - [ ]* 8.6 Write property test for token entropy and hash lookup
    - **Property 25: Session identifiers are high entropy and sessions are isolated**
    - **Validates: Requirements 12.2, 12.4**

- [x] 9. Playable vertical slice
  - [x] 9.1 Implement the minimal FastAPI surface
    - `POST /api/session/bootstrap` (session creation and cookie), CSRF header and Origin check applied to POSTs (from task 8.2), `GET /api/case/brief` (Dashboard_Figure, finance dispute statement, business rules, USD cents note; never Reconciliation or Discrepancy), `GET /api/case/schema` (tables, columns, types, keys, nullability, plain-language descriptions), `POST /api/queries` (returns columns, rows, truncation, total-unknown flag, learner-safe error, timeout, rejection or rate-limit outcome with retry time, and the Audit_Outcome and findings), `GET /api/queries` (chronological history), `GET /api/queries/{id}`
    - Pydantic request and response schemas; later API groups extend this app and these routers
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 4.1, 4.9, 4.11, 5.4, 5.5, 7.4, 7.9, 12.7_

  - [x] 9.2 Build the minimal frontend shell, brief and schema screens
    - Typed API client and React Query hooks sending `Content-Type: application/json` and `X-Tobstack-CSRF: 1` on mutations, bootstrap on load, one-time "earlier work unavailable" notice, privacy notice, simple stage navigation
    - Incident brief (Dashboard_Figure, finance dispute, business rules, USD cents note) and schema view (columns, types, keys, nullability, plain-language descriptions)
    - _Requirements: 1.2, 1.4, 1.5, 1.6, 1.7, 12.6, 12.7, 13.2_

  - [x] 9.3 Build the SQL editor, results, error display, audit feedback and history
    - CodeMirror 6 editor with Run button and Ctrl/Cmd+Enter, result table, truncation message ("Showing first 500 rows. Total row count unknown."), timeout, rejection and error text stating what happened and what to do next, rate-limit retry time, Audit_Outcome and findings beside each record (with the No_Findings notice), chronological history list with detail view and rerun
    - _Requirements: 4.4, 4.6, 4.7, 4.8, 4.9, 4.11, 5.4, 5.5, 5.6, 7.4, 7.9, 7.14, 15.7_

  - [x] 9.4 Write API integration tests for the slice
    - Bootstrap creates a session and cookie; brief never contains Reconciliation or Discrepancy; schema lists all tables and columns; a query submission returns real rows, truncation, errors, timeout, rejection and rate-limit responses with an Audit_Outcome; history lists every attempt including rejected and rate-limited; a request without the CSRF header is refused; a body above 100,000 bytes returns 413 and is not recorded
    - _Requirements: 1.3, 4.1, 4.7, 4.9, 4.11, 4.12, 5.4, 7.1, 12.4_

  - [x] 9.5 Write the vertical slice Playwright smoke test
    - Mandatory smoke test on the Docker Compose stack: open the app, see the incident brief and schema, submit a valid query and see real rows, submit a failing query and see the error text, see the audit feedback, see both attempts in the history list
    - _Requirements: 1.2, 1.4, 4.1, 4.9, 5.4, 7.4, 13.1_

- [x] 10. Checkpoint - Playable vertical slice: a learner can inspect the incident, submit SQL, see real results and audit feedback
  - Ensure all tests pass, including the mandatory slice smoke test (task 9.5), and ask the user if questions arise.

- [x] 11. Hypotheses and reasoning graph
  - [x] 11.1 Implement the Hypothesis and Reasoning Graph service
    - Append-only create, link evidence, change status (requires evidence and interpretation), revise, branch, graph read; never triggered by query execution
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 6.9_

  - [x] 11.2 Add reasoning endpoints
    - `POST /api/hypotheses`, `POST /api/hypotheses/{id}/evidence`, `/status`, `/revise`, `/branch`, `GET /api/reasoning-graph`, extending the existing routers and schemas
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.7, 6.9_

  - [x] 11.3 Add hypothesis and reasoning graph UI panels
    - Hypothesis form, evidence-linking UI against history records, status change, revise and branch actions, React Flow graph with keyboard-operable nodes and a side panel for Evidence_Links, first-query hypothesis prompt that can be dismissed
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.7, 6.9, 13.6, 15.3_

  - [ ]* 11.4 Write property test for reasoning history preservation
    - **Property 13: Status changes and revisions never remove prior nodes**
    - **Validates: Requirements 6.4, 6.8**

  - [ ]* 11.5 Write property test for evidence-required status changes
    - **Property 14: Supported/Falsified status requires evidence**
    - **Validates: Requirements 6.3, 6.9**

- [x] 12. Checkpoint - hypotheses and reasoning graph
  - Ensure all tests pass, ask the user if questions arise.

- [x] 13. Assistance and hints
  - [x] 13.1 Implement the Assistance and Hint service with curated catalogue
    - `HINT_CATALOGUE` static content per phase, stage and tier (no AI); draft the wording during implementation and mark the file with a clear review note that the user must review it against Requirement 9.13 (no figures, Reconciliation, Discrepancy or completed SQL)
    - `request_hint` appends Assistance_Records, lowest unrevealed tier unless higher requested; pure `derive_level` that returns Not_Attempted for the Transfer Phase exactly when the session has no `transfer_starts` row
    - Challenges are never counted as Hints
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 9.7, 9.8, 9.9, 9.10, 9.11, 9.12, 9.13, 8.21_

  - [x] 13.2 Add hint endpoints and UI panel
    - `POST /api/hints`, `GET /api/assistance-levels`; hint request control with tier and reveal list per phase on the existing screens, with Not attempted shown for the Transfer level and never as Unaided
    - _Requirements: 9.1, 9.3, 9.4, 9.11, 10.12_

  - [ ]* 13.3 Write property test for assistance level derivation
    - **Property 15: Assistance level derivation is monotonic and phase-independent**
    - **Validates: Requirements 9.6, 9.7, 9.8, 9.9**

  - [ ]* 13.4 Write property test for Not_Attempted before Transfer start
    - **Property 16: Transfer_Assistance_Level is Not_Attempted until the Transfer Phase begins**
    - **Validates: Requirements 9.7, 9.9, 9.11**

- [x] 14. Consent and Prosecutor
  - [x] 14.1 Implement the Consent Service
    - Append-only grant, decline, withdraw events; current state is the latest event; declining never alters assistance or other features
    - _Requirements: 8.2, 8.4, 8.5, 8.6, 8.7, 8.18_

  - [x] 14.2 Implement the Prosecutor context builder, adapter protocol and fake adapter
    - `ProsecutorContext` with at most 10 sample rows per linked execution, no session id, no unlinked records, no Reconciliation, Discrepancy, Root_Cause or reference results
    - Provider-neutral `generate(context, timeout_s)` Protocol, a fake/stub adapter for tests, and no real provider integration; flag `AI_PROSECUTOR_ENABLED` default off
    - _Requirements: 8.1, 8.8, 8.9, 8.19, 14.7_

  - [x] 14.3 Implement response validation, scripted fallbacks and challenge orchestration
    - Strict Pydantic `ChallengeResponse`, validation (question ends with `?`, evidence refs exist, no SQL-like content, no foreign figures, no figure equal to held Reconciliation or Discrepancy, no correctness verdicts)
    - Deterministic fallback picker for the four required categories; gate on consent and flag; handle timeout (15 s), provider error and validation failure with recorded `fallback_reason`; persist the challenge with source and node, labelled AI or scripted
    - _Requirements: 8.1, 8.10, 8.11, 8.12, 8.13, 8.14, 8.15, 8.16, 8.17, 8.20_

  - [x] 14.4 Add consent and challenge endpoints and UI panels
    - `GET` and `POST /api/consent` (includes the what-would-be-sent notice), `POST /api/challenges`; consent notice listing what would be sent and the recipient type with grant, decline and withdraw; challenge request on a reasoning node, labelled AI-generated or scripted; every non-AI feature stays usable when consent is declined
    - _Requirements: 8.3, 8.4, 8.5, 8.12, 8.17, 8.18, 12.8_

  - [ ]* 14.5 Write property test for context limits
    - **Property 17: Prosecutor context never exceeds its limits**
    - **Validates: Requirements 8.8, 8.9**

  - [ ]* 14.6 Write property test for the AI response validator
    - **Property 18: The AI response validator rejects every non-conforming structured response**
    - **Validates: Requirements 8.10, 8.11, 8.15, 8.20**

  - [ ]* 14.7 Write property test for consent gating with a spy adapter
    - **Property 19: No investigation data leaves the system without consent**
    - **Validates: Requirements 8.2, 8.6, 8.14, 14.7**

- [x] 15. Checkpoint - hints, consent and prosecutor
  - Ensure all tests pass, ask the user if questions arise.

- [x] 16. Root_Cause_Report
  - [x] 16.1 Implement the Report Service
    - Completeness check naming every missing item (including each under-evidenced Distractor), pure `evaluate_report`, single-transaction append of one `report_submissions` row carrying its outcome plus evidence and hypothesis snapshot rows (no insert-then-update); reveal only on `matched`; response includes assistance, hint list and applicable Audit_Findings; plain-text export that includes Reconciliation and Discrepancy only when matched
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7, 10.8, 10.9, 10.10, 10.11, 13.5, 1.3_

  - [x] 16.2 Write report comparison tests
    - Deterministic: completeness validation names every missing item including each Distractor lacking an Execution_Record or note; corrected figure compared in exact cents; cause match; figure-only, cause-only, both-mismatch and matched outcomes; mismatch responses reveal neither Reconciliation, Discrepancy nor the correct cause; reveal and Transfer unlock only after a matched submission; integration check that each submission appends exactly one immutable `report_submissions` row with its outcome and that `lab_app` cannot update or delete it
    - _Requirements: 10.1, 10.2, 10.5, 10.6, 10.7, 10.10, 11.1, 13.5, 14.6, 14.9_

  - [x] 16.3 Add report endpoints and UI
    - `POST /api/report`, `GET /api/report/latest`; report form requiring hypothesis, cause from the Candidate_Cause_List, explanation, supporting evidence, corrected figure in cents and Distractor_Evidence for each Distractor; named missing items; separate figure and cause mismatch messages; reveal on match; printable export
    - _Requirements: 10.1, 10.2, 10.4, 10.5, 10.6, 10.7, 10.11_

  - [ ]* 16.4 Write property test for report completeness
    - **Property 20: Root_Cause_Report validation names every missing item**
    - **Validates: Requirements 10.1, 10.2**

  - [ ]* 16.5 Write property test for report outcome derivation
    - **Property 21: Report outcome is derived exactly from figure and cause**
    - **Validates: Requirements 10.5, 10.6, 10.7, 10.10, 11.1**

- [x] 17. Transfer challenge
  - [x] 17.1 Implement the Transfer Service
    - Start: idempotent insert of the session's single `transfer_starts` row (`session_id`, `report_submission_id`, `report_outcome = 'matched'`) requiring a matched report of the same session; "Transfer Phase started" is the existence of that row and nothing else
    - Answer submission via the executor in transfer context, pure `classify_transfer` (structure first, then exact integer comparison, order and alias independent, differing segment names only), atomic attempt plus Execution_Record for every outcome, attempt count; reference result from the Reference_Computation, never hardcoded
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9, 11.10, 11.11, 11.13_

  - [x] 17.2 Write transfer comparison tests
    - Deterministic: exact cent comparison with zero tolerance; row order and column alias independence; missing, duplicate and additional segment rows and wrong field count and non-integer values named as structural issues; more than 500 rows classified as structural mismatch; mismatch reveals only differing segment names; every outcome (rejected, rate_limited, execution_error, timeout, structural_mismatch, value_mismatch, matched) classified exactly once; integration: each submission appends one Execution_Record and one `transfer_attempts` row in one transaction for every outcome, attempt count equals the row count, submission before the Transfer Phase starts is refused, Transfer unlocks only after a matched report, and Not_Attempted holds until the `transfer_starts` row exists
    - _Requirements: 11.1, 11.4, 11.5, 11.6, 11.7, 11.8, 11.11, 11.13, 9.7, 14.8, 14.10_

  - [x] 17.3 Add transfer endpoints and UI
    - `POST /api/transfer/start`, `POST /api/transfer/answer`, `GET /api/transfer/attempts`; transfer screen with locked state, start confirmation, answer editor, Audit_Findings, outcome, differing segments and attempt count
    - _Requirements: 11.1, 11.2, 11.7, 11.8, 11.10, 11.13_

  - [ ]* 17.4 Write property test for exact order- and alias-independent comparison
    - **Property 22: Transfer comparison is exact, order-independent and alias-independent**
    - **Validates: Requirements 11.6**

  - [ ]* 17.5 Write property test for structural defects
    - **Property 23: Transfer structural defects are always caught**
    - **Validates: Requirements 11.4, 11.7**

  - [ ]* 17.6 Write property test for non-disclosure of correct values
    - **Property 24: Transfer mismatch never reveals correct values**
    - **Validates: Requirements 11.8**

  - [ ]* 17.7 Write property test for outcome classification coverage
    - **Property 27: Transfer outcome classification covers every attempt**
    - **Validates: Requirements 11.5, 11.11, 11.13**

- [x] 18. Checkpoint - report and transfer
  - Ensure all tests pass, ask the user if questions arise.

- [x] 19. Completion summary, hardening and accessibility
  - [x] 19.1 Add the summary endpoint and completion summary screen
    - `GET /api/summary` and UI: graph evolution, hypothesis counts and falsified or revised counts, both assistance levels with hint lists, Transfer outcome, "Not attempted" handling
    - _Requirements: 9.11, 10.12, 11.12, 13.4_

  - [x] 19.2 Add logging policy and error-mapping glue
    - Log `{session_ref, outcome, duration_ms, sqlstate?}` with a truncated hash of the session id; never log query text together with a Session identifier in the same entry; never log cookie tokens or session identifiers in plaintext; consistent learner-readable error bodies that expose no internals, credentials, paths or stack traces
    - _Requirements: 14.12, 4.10, 4.9, 12.2, 12.4_

  - [x] 19.3 Apply the accessibility pass across all screens
    - Keyboard operability for all core interactions, visible `:focus-visible`, labels on every control, AA contrast with text as well as colour for status, text errors stating what happened and what to do next, tablet-responsive layouts
    - _Requirements: 15.1, 15.2, 15.3, 15.4, 15.5, 15.6, 15.7_

  - [x] 19.4 Write API contract integration tests
    - Every mutating endpoint is POST and every GET is read-only; Reconciliation and Discrepancy absent before a matched report; Transfer locked until matched; learner journey through the API
    - _Requirements: 1.3, 10.7, 11.1, 13.1, 14.9_

  - [x] 19.5 Write frontend component and keyboard-navigation tests
    - Vitest + React Testing Library with msw: stage components, truncation and outcome rendering, "Not attempted" never shown as Unaided
    - Keyboard-navigation tests: core interactions operable by keyboard alone (including editor run shortcut and reasoning graph nodes), visible `:focus-visible` focus, every control labelled, errors rendered as text stating what happened and what to do next
    - _Requirements: 4.7, 9.11, 10.12, 15.3, 15.4, 15.5, 15.7_

- [x] 20. Checkpoint - feature complete
  - Ensure all tests pass, ask the user if questions arise.

- [x] 21. Documentation and end-to-end journey
  - [x] 21.1 Write README, deployment notes and launch-gate checklist
    - Document single-worker, single-replica requirement, role credentials and release-phase migrations, health checks, daily purge job, the rate-limit behaviour (every submission reaching the query endpoint is checked; only admitted attempts occupy the 30-per-60-second window; limited attempts are recorded as `rate_limited` and do not extend it; the 413 transport cap is outside the limiter), and the AI provider data-use and retention checklist as documentation only (no provider integration); note that hint wording awaits user review
    - _Requirements: 8.19, 12.5, 14.11_

  - [x] 21.2 Write the final Playwright end-to-end learner-journey smoke test
    - Mandatory: one journey on the Docker Compose stack: brief, hypothesis, query, audit finding, scripted challenge, falsify or revise, report mismatch then match, transfer start, transfer submit
    - _Requirements: 13.1_

- [x] 22. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional Hypothesis property-based permutation tests only and can be skipped for a faster MVP; all deterministic tests (including CSRF, API contract, frontend component and keyboard-navigation tests) are mandatory
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation; the vertical slice checkpoint (task 10) is a playable milestone
- Rate limiting checks every submission reaching the query endpoint; only admitted attempts occupy the window, and limited attempts are recorded as `rate_limited` without extending it (design.md and tasks.md agree)
- Transfer Phase start is derived only from the `transfer_starts` row
- No real AI provider is integrated; the fake adapter and the off-by-default flag are the only AI-related code
- Hint wording (task 13.1) was reviewed and approved by the project owner on December 2, 2026 (see docs/HINT_REVIEW.md)

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3"] },
    { "id": 3, "tasks": ["1.4", "1.5", "2.1", "2.2"] },
    { "id": 4, "tasks": ["2.3", "2.7", "2.8"] },
    { "id": 5, "tasks": ["2.4", "2.9"] },
    { "id": 6, "tasks": ["2.5", "2.6"] },
    { "id": 7, "tasks": ["3"] },
    { "id": 8, "tasks": ["4.1"] },
    { "id": 9, "tasks": ["4.2", "4.6", "4.8"] },
    { "id": 10, "tasks": ["4.3", "4.4", "4.5"] },
    { "id": 11, "tasks": ["4.7", "4.9", "4.10", "4.11"] },
    { "id": 12, "tasks": ["5"] },
    { "id": 13, "tasks": ["6.1", "6.2"] },
    { "id": 14, "tasks": ["6.3", "6.4", "6.5", "6.8", "6.9"] },
    { "id": 15, "tasks": ["6.6", "6.7"] },
    { "id": 16, "tasks": ["7"] },
    { "id": 17, "tasks": ["8.1"] },
    { "id": 18, "tasks": ["8.2", "8.3", "8.4", "8.6"] },
    { "id": 19, "tasks": ["8.5", "9.1"] },
    { "id": 20, "tasks": ["9.2", "9.4"] },
    { "id": 21, "tasks": ["9.3"] },
    { "id": 22, "tasks": ["9.5"] },
    { "id": 23, "tasks": ["10"] },
    { "id": 24, "tasks": ["11.1"] },
    { "id": 25, "tasks": ["11.2", "11.4", "11.5"] },
    { "id": 26, "tasks": ["11.3"] },
    { "id": 27, "tasks": ["12"] },
    { "id": 28, "tasks": ["13.1", "14.1", "14.2"] },
    { "id": 29, "tasks": ["13.2", "13.3", "13.4", "14.3", "14.5"] },
    { "id": 30, "tasks": ["14.4", "14.6", "14.7"] },
    { "id": 31, "tasks": ["15"] },
    { "id": 32, "tasks": ["16.1"] },
    { "id": 33, "tasks": ["16.2", "16.4", "16.5", "17.1"] },
    { "id": 34, "tasks": ["16.3", "17.2", "17.4", "17.5", "17.6", "17.7"] },
    { "id": 35, "tasks": ["17.3"] },
    { "id": 36, "tasks": ["18"] },
    { "id": 37, "tasks": ["19.1"] },
    { "id": 38, "tasks": ["19.2", "19.3"] },
    { "id": 39, "tasks": ["19.4", "19.5"] },
    { "id": 40, "tasks": ["20"] },
    { "id": 41, "tasks": ["21.1", "21.2"] },
    { "id": 42, "tasks": ["22"] }
  ]
}
```
