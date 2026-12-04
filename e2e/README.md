# End-to-end tests

Playwright smoke tests that run against the Docker Compose stack (postgres, release job, api, web).

## One-time setup

1. Create `.env` in the repository root with every variable listed in the root `README.md` (Local setup). `.env` is gitignored; never commit it.
   - Generate each password yourself, for example `openssl rand -hex 16`.
   - Inside compose the database host is `postgres`, for example
     `DB_URL_APP=postgresql://lab_app:<LAB_APP_PASSWORD>@postgres:5432/<POSTGRES_DB>`. Use the matching role passwords.
   - For local http use `APP_ENV=dev` (non-Secure dev cookie) and `ALLOWED_ORIGINS=http://localhost:8080`.
2. `cd e2e && npm ci && npx playwright install chromium`

## Run

```sh
docker compose up -d --build --wait   # from the repo root; release job runs roles, migrations, grants, seed
cd e2e && npm test                    # E2E_BASE_URL defaults to http://localhost:8080
docker compose down -v                # tear down and drop the database volume
```

If you set `WEB_PORT`, set `ALLOWED_ORIGINS` and `E2E_BASE_URL` to match.
