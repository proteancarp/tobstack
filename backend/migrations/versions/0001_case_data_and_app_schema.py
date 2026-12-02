"""case_data and app schemas

Revision ID: 0001
Revises:
Schemas `case_data` and `app` and the roles are created by db/bootstrap/01_roles.sql.
Table-level grants are applied by db/bootstrap/02_grants.sql after this migration.
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

CASE_DATA = """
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
"""

APP = """
CREATE TABLE app.sessions (
    id             uuid PRIMARY KEY,
    token_hash     bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_active_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.execution_records (
    id              uuid PRIMARY KEY,
    session_id      uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    context         text NOT NULL CHECK (context IN ('investigation','transfer')),
    query_text      text NOT NULL,
    submitted_at    timestamptz NOT NULL,
    outcome         text NOT NULL CHECK (outcome IN ('success','error','rejected','timeout','rate_limited')),
    duration_ms     integer NOT NULL,
    row_count       integer NULL,
    truncated       boolean NOT NULL DEFAULT false,
    total_row_count integer NULL,
    error_message   text NULL,
    columns_json    jsonb NULL,
    rows_json       jsonb NULL,
    audit_outcome            text  NOT NULL CHECK (audit_outcome IN ('Findings','No_Findings','Unsupported','Inconclusive')),
    audit_unsupported_reason text  NULL,
    audit_findings_json      jsonb NOT NULL DEFAULT '[]',
    audit_inconclusive_json  jsonb NOT NULL DEFAULT '[]',
    retry_after_s            integer NULL CHECK (retry_after_s IS NULL OR retry_after_s >= 1),
    CHECK ((audit_outcome = 'Unsupported') = (audit_unsupported_reason IS NOT NULL)),
    CHECK (truncated = false OR total_row_count IS NULL),
    CHECK ((outcome = 'rate_limited') = (retry_after_s IS NOT NULL)),
    UNIQUE (session_id, id)
);

CREATE TABLE app.reasoning_nodes (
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

CREATE TABLE app.reasoning_edges (
    id           uuid PRIMARY KEY,
    session_id   uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    from_node_id uuid NOT NULL,
    to_node_id   uuid NOT NULL,
    relationship text NOT NULL CHECK (relationship IN ('revised_from','branched_from','supported_by','falsified_by')),
    FOREIGN KEY (session_id, from_node_id) REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, to_node_id)   REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.evidence_links (
    id                  uuid PRIMARY KEY,
    session_id          uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    reasoning_node_id   uuid NOT NULL,
    execution_record_id uuid NOT NULL,
    note                text NOT NULL,
    created_at          timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, reasoning_node_id)   REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, execution_record_id) REFERENCES app.execution_records(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.assistance_records (
    id          uuid PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    phase       text NOT NULL CHECK (phase IN ('investigation','transfer')),
    stage       text NOT NULL,
    tier        integer NOT NULL CHECK (tier IN (1,2,3)),
    hint_id     text NOT NULL,
    revealed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.consent_events (
    id          uuid PRIMARY KEY,
    session_id  uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    decision    text NOT NULL CHECK (decision IN ('granted','declined','withdrawn')),
    recorded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.challenges (
    id                 uuid PRIMARY KEY,
    session_id         uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    reasoning_node_id  uuid NOT NULL,
    source             text NOT NULL CHECK (source IN ('ai','scripted')),
    fallback_reason    text NULL,
    challenge_kind     text NOT NULL,
    text               text NOT NULL,
    evidence_refs_json jsonb NOT NULL DEFAULT '[]',
    created_at         timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, reasoning_node_id) REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

CREATE TABLE app.report_submissions (
    id                           uuid PRIMARY KEY,
    session_id                   uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    submitted_at                 timestamptz NOT NULL DEFAULT now(),
    outcome                      text NOT NULL CHECK (outcome IN
        ('rejected_incomplete','figure_mismatch','cause_mismatch','both_mismatch','matched')),
    selected_cause               text NULL,
    explanation                  text NULL,
    corrected_figure_minor_units bigint NULL,
    missing_items_json           jsonb NULL,
    figure_matches               boolean NULL,
    cause_matches                boolean NULL,
    CHECK ((outcome = 'rejected_incomplete') = (figure_matches IS NULL AND cause_matches IS NULL)),
    CHECK (outcome <> 'matched' OR (figure_matches AND cause_matches)),
    UNIQUE (session_id, id),
    UNIQUE (session_id, id, outcome)
);

CREATE TABLE app.report_evidence (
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

CREATE TABLE app.report_hypotheses (
    session_id           uuid NOT NULL REFERENCES app.sessions(id) ON DELETE CASCADE,
    report_submission_id uuid NOT NULL,
    reasoning_node_id    uuid NOT NULL,
    final_status         text NOT NULL,
    PRIMARY KEY (report_submission_id, reasoning_node_id),
    FOREIGN KEY (session_id, report_submission_id) REFERENCES app.report_submissions(session_id, id) ON DELETE CASCADE,
    FOREIGN KEY (session_id, reasoning_node_id)    REFERENCES app.reasoning_nodes(session_id, id) ON DELETE CASCADE
);

-- The Transfer Phase start is exactly the existence of this row; sessions has no such column.
CREATE TABLE app.transfer_starts (
    session_id           uuid PRIMARY KEY REFERENCES app.sessions(id) ON DELETE CASCADE,
    started_at           timestamptz NOT NULL DEFAULT now(),
    report_submission_id uuid NOT NULL,
    report_outcome       text NOT NULL DEFAULT 'matched' CHECK (report_outcome = 'matched'),
    UNIQUE (session_id),
    FOREIGN KEY (session_id, report_submission_id, report_outcome)
        REFERENCES app.report_submissions(session_id, id, outcome) ON DELETE CASCADE
);

CREATE TABLE app.transfer_attempts (
    id                      uuid PRIMARY KEY,
    session_id              uuid NOT NULL REFERENCES app.transfer_starts(session_id) ON DELETE CASCADE,
    execution_record_id     uuid NOT NULL,
    outcome                 text NOT NULL CHECK (outcome IN
        ('rejected','rate_limited','execution_error','timeout','structural_mismatch','value_mismatch','matched')),
    structural_issue        text NULL,
    differing_segments_json jsonb NULL,
    attempted_at            timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, execution_record_id) REFERENCES app.execution_records(session_id, id) ON DELETE CASCADE,
    UNIQUE (execution_record_id)
);

-- Retention purge. All child rows go via ON DELETE CASCADE from app.sessions, so the function
-- needs only one DELETE and lab_app/lab_maintenance never hold DELETE on any table.
CREATE FUNCTION app.purge_inactive_sessions(cutoff timestamptz) RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, app
AS $$
DECLARE
    n bigint;
BEGIN
    DELETE FROM app.sessions WHERE last_active_at < cutoff;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;
REVOKE ALL ON FUNCTION app.purge_inactive_sessions(timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.purge_inactive_sessions(timestamptz) TO lab_maintenance;
"""


def upgrade() -> None:
    op.execute(CASE_DATA)
    op.execute(APP)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.purge_inactive_sessions(timestamptz)")
    op.execute("""
DROP TABLE IF EXISTS app.transfer_attempts, app.transfer_starts, app.report_hypotheses,
  app.report_evidence, app.report_submissions, app.challenges, app.consent_events,
  app.assistance_records, app.evidence_links, app.reasoning_edges, app.reasoning_nodes,
  app.execution_records, app.sessions,
  case_data.refunds, case_data.order_items, case_data.orders, case_data.customers
""")
