# tobStack

A hosted single-page app where a learner investigates one incident ("Vanishing Ledger Cents") by running real SQL against a fixed dataset. The learner records hypotheses and evidence, gets deterministic rule-based audit feedback and scripted (or, optionally, AI) challenges, submits a root-cause report, and then unlocks a transfer challenge. There are no user accounts. State is keyed by an anonymous, server-issued session cookie.

The spec lives in `.kiro/specs/tobstack/` (requirements, design, tasks).

## Architecture

- **Frontend** (`frontend/`): React + TypeScript (Vite), served by nginx, which proxies `/api` to the backend on the same origin.
- **Backend** (`backend/`): FastAPI, run as exactly one Uvicorn worker in one replica. It holds the safe-subset SQL validator, the query executor and rate limiter, the auditor, the reasoning graph, hints, consent and prosecutor, report and transfer services.
- **PostgreSQL 16**: one instance with two schemas. `case_data` is the fixed, read-only dataset. `app` holds session state and is append-only (except `sessions.last_active_at`). Five roles with disjoint duties enforce the boundaries in the database. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
- **Release job**: creates roles, runs Alembic migrations, applies grants and seeds the dataset. It runs at deploy time only.

## Local setup

1. Create a `.env` file in the repository root and set every variable in the table below, one `NAME=value` per line. No template is committed. `.env` and every other `.env*` file are gitignored. Never commit them.

   | Variable | Format |
   |---|---|
   | `APP_ENV` | `dev` for local http (non-Secure dev cookie); a production value requires HTTPS |
   | `ALLOWED_ORIGINS` | the exact browser origin, e.g. `http://localhost:8080` |
   | `AI_PROSECUTOR_ENABLED` | `false` (keep false; see [docs/AI_PROVIDER_LAUNCH_GATE.md](docs/AI_PROVIDER_LAUNCH_GATE.md)) |
   | `MAX_QUERY_CHARS` | integer, e.g. `20000` |
   | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | bootstrap superuser and database for the compose `postgres` service |
   | `LAB_MIGRATOR_PASSWORD`, `LAB_APP_PASSWORD`, `LAB_LEARNER_RO_PASSWORD`, `LAB_REFERENCE_RO_PASSWORD`, `LAB_MAINTENANCE_PASSWORD` | one generated password per role, e.g. from `openssl rand -hex 16` |
   | `DB_URL_APP`, `DB_URL_LEARNER_RO`, `DB_URL_REFERENCE_RO`, `DB_URL_MAINTENANCE`, `DB_URL_MIGRATOR` | `postgresql://<role>:<password>@postgres:5432/<database>` using the matching role and password (host `postgres` inside compose) |
   | `WEB_PORT` | optional host port, default `8080`; `ALLOWED_ORIGINS` must match |

2. Build and start the stack (postgres, release job, api, web):

   ```sh
   docker compose up -d --build --wait
   ```

3. Open <http://localhost:8080>.

## Tests

- Backend (needs the `backend/.venv` environment; integration tests need a reachable PostgreSQL):

  ```sh
  cd backend && .venv/bin/python -m pytest
  ```

- Frontend:

  ```sh
  cd frontend && npm ci && npm test
  ```

- Playwright end-to-end tests run against the compose stack. See [e2e/README.md](e2e/README.md).

## Project layout

```
backend/app/        FastAPI app: api, audit, case, execution, sql (validator), reasoning,
                    assistance, consent, prosecutor, report, transfer, sessions, maintenance
backend/migrations/ Alembic migrations (case_data and app schemas)
db/bootstrap/       01_roles.sql, 02_grants.sql, apply.sh (roles | grants)
frontend/           React + TypeScript SPA, Dockerfile, nginx.conf
e2e/                Playwright tests
docs/               Deployment, AI launch gate, hint review
```

## Docs

- [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
- [docs/AI_PROVIDER_LAUNCH_GATE.md](docs/AI_PROVIDER_LAUNCH_GATE.md)
- [docs/HINT_REVIEW.md](docs/HINT_REVIEW.md)
