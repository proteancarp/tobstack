"""Retention purge job (Requirement 12.5).

Deletes sessions idle for more than 30 days; every owned row goes with them via ON DELETE
CASCADE. Runs as `lab_maintenance`, whose only privilege is EXECUTE on
`app.purge_inactive_sessions(timestamptz)`.

Scheduling: the deployment is a single instance, so the job is a separate CLI invoked once a day
by the platform scheduler (cron, Kubernetes CronJob, Fly/Render scheduled job, systemd timer):

    0 3 * * *  cd /app && DB_URL_MAINTENANCE=... python -m app.maintenance.purge

No scheduler runs inside the web process. That would tie the purge to web uptime and restarts,
force the API to hold the maintenance credential (which only this job should have), and add
nothing a one-line cron entry does not. The purge is idempotent, so a missed or repeated run is
harmless.

Only the deleted count is logged; no session identifiers or other data.
"""
from __future__ import annotations

import logging
import os
import sys

import psycopg

logger = logging.getLogger("app.maintenance.purge")

RETENTION_INTERVAL = "30 days"


def run_purge(conninfo: str) -> int:
    """Purge sessions idle for more than 30 days. Returns the number of sessions deleted."""
    with psycopg.connect(conninfo, autocommit=True) as conn:
        row = conn.execute(
            "SELECT app.purge_inactive_sessions(now() - %s::interval)", (RETENTION_INTERVAL,)
        ).fetchone()
    return int(row[0])


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    conninfo = os.environ.get("DB_URL_MAINTENANCE", "").strip()
    if not conninfo:
        logger.error("DB_URL_MAINTENANCE is not set")
        return 2
    try:
        deleted = run_purge(conninfo)
    except Exception as exc:  # never log the conninfo or message (may contain credentials)
        logger.error("purge failed (%s)", type(exc).__name__)
        return 1
    logger.info("purged %d inactive session(s)", deleted)
    return 0


if __name__ == "__main__":
    sys.exit(main())
