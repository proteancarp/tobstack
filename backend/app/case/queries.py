"""Fixed SQL for the Case: the defective Dashboard_Logic and an independent reference query.

Both are schema-qualified constants, each returning one column
(``net_sales_minor_units``) in Minor_Units (USD cents).
"""

DASHBOARD_LOGIC_SQL = """\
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
CROSS JOIN fanned_refunds
"""

REFERENCE_NET_SALES_SQL = """\
-- Reference SQL: correct net sales, written independently of Dashboard_Logic.
-- Refunds and items are aggregated in separate scopes, each filtered to
-- Completed orders through a semi-join, so no row is multiplied.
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
CROSS JOIN refunds_total
"""
