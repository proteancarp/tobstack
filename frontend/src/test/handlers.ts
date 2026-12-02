import { http, HttpResponse } from "msw";
import type {
  AssistanceLevelsOut, BriefResponse, ConsentOut, GraphOut, QueryRecordDetail,
  QueryRecordSummary, SchemaResponse, SummaryOut, TransferStatusOut,
} from "../api/types";

// Shared msw handlers. Each test file may override a route with server.use(...).

export const brief: BriefResponse = {
  title: "Vanishing Ledger Cents",
  summary: "Finance says the dashboard is wrong.",
  dashboard_figure_minor_units: 1234500,
  dashboard_figure_display: "$12,345.00",
  finance_dispute: "Finance disputes the dashboard net sales figure.",
  business_rules: ["Only Completed orders count."],
  currency_note: "All amounts are USD cents.",
};

export const schema: SchemaResponse = {
  tables: [
    {
      name: "orders",
      description: "Customer orders.",
      columns: [
        { name: "order_id", data_type: "bigint", nullable: false, is_primary_key: true, references: null, description: "Order key." },
        { name: "status", data_type: "text", nullable: true, is_primary_key: false, references: null, description: "Order status." },
      ],
    },
  ],
};

export const emptyAudit = {
  outcome: "No_Findings", findings: [], inconclusive_rules: [], unsupported_reason: null,
  notice: "No findings does not mean the query is correct.",
};

export function makeRecord(over: Partial<QueryRecordDetail> = {}): QueryRecordDetail {
  return {
    id: "q1", context: "investigation", query_text: "SELECT 1", submitted_at: "2024-01-01T10:00:00Z",
    outcome: "success", duration_ms: 5, row_count: 1, truncated: false, total_row_count: 1,
    total_row_count_known: true, error_message: null, retry_after_s: null, audit: emptyAudit,
    columns: ["n"], rows: [[1]], truncation_message: null, rejection_category: null,
    ...over,
  };
}

export const levelsUnaided: AssistanceLevelsOut = {
  investigation: { level: "Unaided", hints: [] },
  transfer: { level: "Not_Attempted", hints: [] },
};

export const graphWithNode: GraphOut = {
  nodes: [
    {
      id: "n1", node_type: "hypothesis", claim: "Refunds fan out", rationale: "Join repeats rows",
      confidence: "High", status: null, current_status: "Open", created_at: "2024-01-01T10:00:00Z",
      evidence_links: [
        { id: "l1", reasoning_node_id: "n1", execution_record_id: "q1", note: "Shows duplicate rows", created_at: "2024-01-01T10:01:00Z" },
      ],
    },
  ],
  edges: [],
};

export const consentUnavailable: ConsentOut = {
  state: "not_given", ai_available: false,
  notice: { what_is_sent: [], not_sent: [], recipient: "", purpose: "", statement: "" },
};

export const consentAvailable: ConsentOut = {
  state: "not_given", ai_available: true,
  notice: {
    what_is_sent: ["Your hypotheses"], not_sent: ["Your session identifier"],
    recipient: "an external AI provider", purpose: "Write a challenge.",
    statement: "Nothing is sent unless you agree.",
  },
};

export const transferLocked: TransferStatusOut = {
  question: "Compute net revenue per segment.", required_fields: ["segment", "net_revenue"],
  unlocked: false, started: false, attempt_count: 0, locked_message: "Match your report to unlock this.",
};

export const summaryNotAttempted: SummaryOut = {
  timeline: [], hypothesis_count: 0, falsified_count: 0, revised_count: 0,
  investigation: { level: "Unaided", level_label: "Unaided", hints: [] },
  transfer: { level: "Not_Attempted", level_label: "Not attempted", hints: [], outcome: "not_attempted", attempt_count: null },
  report_outcome: null,
};

const summaries: QueryRecordSummary[] = [];

export const handlers = [
  http.post("/api/session/bootstrap", () => HttpResponse.json({ new_session: false, notice: null })),
  http.get("/api/case/brief", () => HttpResponse.json(brief)),
  http.get("/api/case/schema", () => HttpResponse.json(schema)),
  http.get("/api/queries", () => HttpResponse.json({ items: summaries })),
  http.post("/api/queries", () => HttpResponse.json(makeRecord())),
  http.get("/api/reasoning-graph", () => HttpResponse.json({ nodes: [], edges: [] })),
  http.get("/api/assistance-levels", () => HttpResponse.json(levelsUnaided)),
  http.get("/api/consent", () => HttpResponse.json(consentUnavailable)),
  http.get("/api/challenges", () => HttpResponse.json({ items: [] })),
  http.get("/api/report/candidates", () =>
    HttpResponse.json({
      causes: [{ id: "fanout", label: "Refund join fan-out" }, { id: "nulls", label: "NULL discounts" }],
      distractor_ids: ["nulls"],
    })),
  http.get("/api/report/latest", () => new HttpResponse(null, { status: 404 })),
  http.get("/api/transfer/status", () => HttpResponse.json(transferLocked)),
  http.get("/api/transfer/attempts", () => HttpResponse.json({ attempt_count: 0, items: [] })),
  http.get("/api/summary", () => HttpResponse.json(summaryNotAttempted)),
];

import type { ReportOut } from "../api/types";

export function makeReport(over: Partial<ReportOut> = {}): ReportOut {
  return {
    id: "r1", submitted_at: "2024-01-01T10:00:00Z", outcome: "figure_mismatch",
    message: "Your report was compared with the case.", selected_cause: "fanout",
    selected_cause_label: "Refund join fan-out", explanation: "x",
    corrected_figure_minor_units: 100, figure_matches: false, cause_matches: true,
    missing_items: [], hypotheses: [], evidence: [],
    assistance: {
      investigation_level: "Unaided", investigation_hints: [],
      transfer_level: "Not_Attempted", transfer_hints: [],
    },
    revealed: null, ...over,
  };
}
