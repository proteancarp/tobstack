"""Seed-if-empty step for case_data. Run in the release job as lab_migrator:

    DB_URL_MIGRATOR=postgresql://... python -m app.case.seed
"""
from __future__ import annotations

import os
import sys

import psycopg

from app.case.generator import DEFAULT_SEED, generate_dataset, self_check

TABLES = ("customers", "orders", "order_items", "refunds")  # FK insert order
COLUMNS = {
    "customers": ("customer_id", "customer_segment"),
    "orders": ("order_id", "customer_id", "status"),
    "order_items": ("order_item_id", "order_id", "quantity",
                    "unit_price_minor_units", "discount_minor_units"),
    "refunds": ("refund_id", "order_id", "status", "amount_minor_units"),
}


def seed_if_empty(conninfo: str, seed: int = DEFAULT_SEED) -> bool:
    """Insert the Dataset in one transaction if all four tables are empty.

    Returns True if seeded, False if skipped. Refuses a partially filled database.
    """
    rows = generate_dataset(seed)
    self_check(rows)  # never seed data that violates the invariants
    with psycopg.connect(conninfo) as conn:  # commits on clean exit, rolls back on error
        with conn.cursor() as cur:
            cur.execute("LOCK TABLE case_data.customers, case_data.orders, "
                        "case_data.order_items, case_data.refunds IN EXCLUSIVE MODE")
            counts = []
            for t in TABLES:
                cur.execute(f"SELECT count(*) FROM case_data.{t}")  # fixed identifiers
                counts.append(cur.fetchone()[0])
            if all(c == 0 for c in counts):
                for t in TABLES:
                    cols = COLUMNS[t]
                    cur.executemany(
                        f"INSERT INTO case_data.{t} ({', '.join(cols)}) "
                        f"VALUES ({', '.join(['%s'] * len(cols))})",
                        [tuple(r[c] for c in cols) for r in rows[t]])
                return True
            if any(c == 0 for c in counts):
                raise RuntimeError(f"case_data partially populated: {dict(zip(TABLES, counts))}")
            return False


def main() -> int:
    url = os.environ.get("DB_URL_MIGRATOR")
    if not url:
        print("DB_URL_MIGRATOR is required", file=sys.stderr)
        return 2
    print("seeded" if seed_if_empty(url) else "case_data already populated; skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
