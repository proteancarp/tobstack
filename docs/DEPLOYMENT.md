# Deployment notes

## One worker, one replica

The API must run as **exactly one Uvicorn worker in exactly one replica** (the Dockerfile `CMD` passes `--workers 1`). The per-session rate limiter and the cached Reconciliation/Discrepancy values live in process memory. With more workers or replicas each process keeps its own 30-per-minute window, so the effective limit multiplies, and each holds its own cache. Disable autoscaling. Scaling out first requires moving the limiter and cache to a shared store. The limiter state is lost on restart, which briefly resets budgets.

## Database roles and credentials

| Role | Used by | Credential |
|---|---|---|
| `lab_migrator` | release job only (owns schemas, runs migrations, grants, seed) | `DB_URL_MIGRATOR` |
| `lab_app` | API (append-only `app` schema; `UPDATE` only on `sessions.last_active_at`; no `DELETE`) | `DB_URL_APP` |
| `lab_learner_ro` | API, learner SQL only (`SELECT` on the four `case_data` tables) | `DB_URL_LEARNER_RO` |
| `lab_reference_ro` | API, reference computation and startup invariant check | `DB_URL_REFERENCE_RO` |
| `lab_maintenance` | purge job only (`EXECUTE` on `app.purge_inactive_sessions`) | `DB_URL_MAINTENANCE` |

The API container receives only the app, learner and reference URLs. It never receives `DB_URL_MIGRATOR`, `DB_URL_MAINTENANCE` or the superuser URL. Supply credentials through environment variables or a secrets manager. Never commit them or log them.

## Release job

Run at deploy time, before the new API version serves traffic. The order is fixed (see the `release` service in `docker-compose.yml`):

1. `/db/bootstrap/apply.sh roles` creates the five roles (needs `ADMIN_URL` and the five `LAB_*_PASSWORD` values).
2. `alembic upgrade head` applies migrations as `lab_migrator`.
3. `/db/bootstrap/apply.sh grants` applies `02_grants.sql`.
4. `python -m app.case.seed` seeds the dataset if empty. Redeploys do not duplicate data.

**Re-apply grants after every migration.** New tables and functions do not carry the grants automatically, so step 3 must run after each `alembic upgrade head`. The release command above already does this.

## Startup invariant check

At boot the API runs the Case invariant checker through `lab_reference_ro` and warms the reveal cache (`app.case.check.verify_and_cache`). A violation or an unreachable case database raises during startup, so the process does not start serving. `VERIFY_CASE_ON_STARTUP` (default true) controls this and is ignored under `APP_ENV=test`. Leave it on in every deployed environment.

## Health checks

- The compose `api` service uses a TCP check on port 8000. `web` starts only after `api` is healthy, and `api` only after the release job completes successfully.
- Because the invariant check runs before serving, a listening API means the case data passed verification.
- There is **no HTTP `/healthz` endpoint yet** (the design describes one). If your platform needs an HTTP probe, add it first. Until then use a TCP probe on port 8000.

## Retention purge (daily)

Sessions idle for more than 30 days are deleted with all owned rows by `app.purge_inactive_sessions`. Run it once a day from an external scheduler. It must not run inside the API process, because the API must not hold the maintenance credential:

```sh
cd /app && DB_URL_MAINTENANCE=<maintenance-url> python -m app.maintenance.purge
```

Example cron entry:

```
0 3 * * *  cd /app && DB_URL_MAINTENANCE=<maintenance-url> python -m app.maintenance.purge
```

The job is idempotent, so a missed or repeated run is harmless. It logs only the deleted count.

## Rate limiting

- Every SQL submission that reaches the query endpoint is checked by the per-session limiter, whether it is valid, unparseable, rejected by the validator or over `MAX_QUERY_CHARS`.
- The limit is 30 admitted attempts in a rolling 60-second window. Only **admitted** attempts occupy the window.
- A limited attempt is recorded as an Execution_Record with outcome `rate_limited` and a `retry_after` computed from the oldest admitted attempt. It never executes against PostgreSQL and does **not** enter or extend the window. Waiting `retry_after` seconds always readmits the learner.
- Limited attempts are audited when the text is within `MAX_QUERY_CHARS` and parseable (validator rejection gives `Unsupported`). Unparseable and over-length text gets `Unsupported`.

## Transport cap

Request bodies above **100,000 bytes** are refused with HTTP 413 by the HTTP layer before the endpoint handler runs. They are outside the limiter, are not counted and are not recorded. This path relies on the transport cap and any host-level protection. `MAX_QUERY_CHARS` (default 20,000) applies to text that reaches the handler.

## HTTPS, cookies and origins

- Production must be served over **HTTPS**. The session cookie is `__Host-tobstack_session` (HttpOnly, Secure, SameSite=Lax, Path=/), and the backend refuses to run in production mode with a non-Secure cookie.
- `APP_ENV=dev` is for local http only. It uses the non-Secure cookie `tobstack_session`.
- `ALLOWED_ORIGINS` must equal the exact browser origin (scheme, host and port). State-changing requests need a matching `Origin` (or `Referer`), `Content-Type: application/json` and `X-Tobstack-CSRF: 1`. No CORS is enabled.

## Data safety

Do not run `docker compose down -v` against data you need. `-v` deletes the `pgdata` volume, which removes all sessions and the seeded case. Use `docker compose down` to stop the stack while keeping data.

## Logging policy

Write-path logs carry `{session_ref, outcome, duration_ms, sqlstate?}`, where `session_ref` is a truncated hash of the internal session id. Query text is never logged together with a session identifier. Cookies, tokens and plaintext session ids are never logged. Query text lives only in `app.execution_records`. Learner-facing errors expose no internals, credentials, paths or stack traces. The policy is implemented in `backend/app/logging_policy.py`.

## AI prosecutor

`AI_PROSECUTOR_ENABLED` stays `false`. See [AI_PROVIDER_LAUNCH_GATE.md](AI_PROVIDER_LAUNCH_GATE.md).
