// Mirrors backend/app/api/schemas.py.

export interface BootstrapResponse {
  new_session: boolean;
  notice: string | null;
}

export interface BriefResponse {
  title: string;
  summary: string;
  dashboard_figure_minor_units: number;
  dashboard_figure_display: string;
  finance_dispute: string;
  business_rules: string[];
  currency_note: string;
}

export interface ColumnOut {
  name: string;
  data_type: string;
  nullable: boolean;
  is_primary_key: boolean;
  references: string | null;
  description: string;
}

export interface TableOut {
  name: string;
  description: string;
  columns: ColumnOut[];
}

export interface SchemaResponse {
  tables: TableOut[];
}

export interface QueryRequest {
  sql_text: string;
}

export interface AuditFindingOut {
  rule_id: string;
  matched_part: string;
  reason: string;
}

export interface AuditOut {
  outcome: string;
  findings: AuditFindingOut[];
  inconclusive_rules: string[];
  unsupported_reason: string | null;
  notice: string | null;
}

export interface QueryRecordSummary {
  id: string;
  context: string;
  query_text: string;
  submitted_at: string;
  outcome: string;
  duration_ms: number;
  row_count: number | null;
  truncated: boolean;
  total_row_count: number | null;
  total_row_count_known: boolean;
  error_message: string | null;
  retry_after_s: number | null;
  audit: AuditOut;
}

export interface QueryRecordDetail extends QueryRecordSummary {
  columns: string[] | null;
  rows: unknown[][] | null;
  truncation_message: string | null;
  rejection_category: string | null;
}

export interface QueryHistoryResponse {
  items: QueryRecordSummary[];
}

// Reasoning graph; mirrors backend/app/api/reasoning.py.
export type Confidence = "Low" | "Medium" | "High";

export interface HypothesisRequest {
  claim: string;
  rationale: string;
  confidence: Confidence | "";
}

export interface EvidenceRequest {
  execution_record_ids: string[];
  note: string;
}

export interface StatusRequest {
  status: "Supported" | "Falsified";
  evidence_link_ids: string[];
  interpretation: string;
}

export interface NodeOut {
  id: string;
  node_type: string;
  claim: string | null;
  rationale: string | null;
  confidence: string | null;
  status: string | null;
  created_at: string;
}

export interface EvidenceLinkOut {
  id: string;
  reasoning_node_id: string;
  execution_record_id: string;
  note: string;
  created_at: string;
}

export interface GraphNode extends NodeOut {
  current_status: string | null;
  evidence_links: EvidenceLinkOut[];
}

export interface EdgeOut {
  id: string;
  from_node_id: string;
  to_node_id: string;
  relationship: string;
}

export interface GraphOut {
  nodes: GraphNode[];
  edges: EdgeOut[];
}

export interface EvidenceResponse {
  links: EvidenceLinkOut[];
}

// Assistance / hints (backend/app/api/assistance.py)
export type HintPhase = "investigation" | "transfer";
export type AssistanceLevel = "Not_Attempted" | "Unaided" | "Light" | "Heavy";

export interface HintRequest {
  phase: HintPhase;
  stage: string;
  requested_tier?: number;
}

export interface HintOut {
  hint_id: string;
  tier: number;
  text: string;
  phase: HintPhase;
  stage: string;
}

export interface HintResponse {
  hint: HintOut | null;
  no_more_hints: boolean;
  message: string | null;
}

export interface PhaseAssistanceOut {
  level: AssistanceLevel;
  hints: HintOut[];
}

export interface AssistanceLevelsOut {
  investigation: PhaseAssistanceOut;
  transfer: PhaseAssistanceOut;
}

// Consent and challenges (backend/app/api/challenges.py)
export type ConsentDecision = "grant" | "decline" | "withdraw";
export type ConsentState = "not_given" | "granted" | "declined" | "withdrawn";

export interface ConsentNotice {
  what_is_sent: string[];
  not_sent: string[];
  recipient: string;
  purpose: string;
  statement: string;
}

export interface ConsentOut {
  state: ConsentState;
  ai_available: boolean;
  notice: ConsentNotice;
}

export interface ChallengeEvidenceRef {
  type: string;
  id: string;
  label: string;
}

export interface ChallengeOut {
  id: string;
  node_id: string;
  kind: string;
  question: string;
  source: "ai" | "scripted";
  label: string;
  evidence_refs: ChallengeEvidenceRef[];
  note: string | null;
  created_at: string;
}

export interface ChallengeList {
  items: ChallengeOut[];
}

// Root_Cause_Report; mirrors backend/app/api/report.py.
export interface CandidateOut {
  id: string;
  label: string;
}

export interface CandidatesOut {
  causes: CandidateOut[];
  distractor_ids: string[];
}

export interface ReportRequest {
  selected_cause: string | null;
  explanation: string | null;
  supporting_execution_ids: string[];
  corrected_figure_minor_units: number | null;
  distractor_evidence: Record<string, { execution_id: string | null; note: string | null }>;
}

export type ReportOutcome =
  | "rejected_incomplete"
  | "figure_mismatch"
  | "cause_mismatch"
  | "both_mismatch"
  | "matched";

export interface ReportEvidenceOut {
  role: string;
  distractor_id: string | null;
  execution_record_id: string;
  note: string;
  query_text: string;
  columns: string[] | null;
  result_excerpt: unknown[][] | null;
  audit_outcome: string;
  audit_findings: Record<string, unknown>[];
}

export interface ReportHintRef {
  hint_id: string;
  stage: string;
  tier: number;
}

export interface ReportOut {
  id: string;
  submitted_at: string;
  outcome: ReportOutcome;
  message: string;
  selected_cause: string | null;
  selected_cause_label: string | null;
  explanation: string | null;
  corrected_figure_minor_units: number | null;
  figure_matches: boolean | null;
  cause_matches: boolean | null;
  missing_items: { code: string; label: string }[];
  hypotheses: {
    reasoning_node_id: string;
    claim: string | null;
    rationale: string | null;
    confidence: string | null;
    final_status: string;
  }[];
  evidence: ReportEvidenceOut[];
  assistance: {
    investigation_level: AssistanceLevel;
    investigation_hints: ReportHintRef[];
    transfer_level: AssistanceLevel;
    transfer_hints: ReportHintRef[];
  };
  revealed: { reconciliation_minor_units: number; discrepancy_minor_units: number } | null;
}

export interface TransferStatusOut {
  question: string;
  required_fields: string[];
  unlocked: boolean;
  started: boolean;
  attempt_count: number;
  locked_message: string | null;
}

export interface TransferStartOut {
  started: boolean;
  newly_started: boolean;
  started_at: string;
}

export interface TransferAnswerOut {
  outcome: string;
  message: string;
  structural_issues: string[];
  differing_segments: string[];
  attempt_count: number;
  execution: QueryRecordDetail;
}

export interface TransferAttemptOut {
  id: string;
  execution_record_id: string;
  attempted_at: string;
  outcome: string;
  structural_issues: string[];
  differing_segments: string[];
}

export interface TransferAttemptsOut {
  attempt_count: number;
  items: TransferAttemptOut[];
}

// Completion summary (backend/app/api/summary.py)
export interface SummaryTimelineEvent {
  kind: "created" | "revised" | "branched" | "supported" | "falsified";
  at: string;
  claim: string;
}

export interface SummaryHint {
  hint_id: string;
  tier: number;
  stage: string;
  phase: string;
}

export interface SummaryPhase {
  level: AssistanceLevel;
  level_label: string;
  hints: SummaryHint[];
}

export interface SummaryTransfer extends SummaryPhase {
  outcome: "not_attempted" | "in_progress" | "matched";
  attempt_count: number | null;
}

export interface SummaryOut {
  timeline: SummaryTimelineEvent[];
  hypothesis_count: number;
  falsified_count: number;
  revised_count: number;
  investigation: SummaryPhase;
  transfer: SummaryTransfer;
  report_outcome: string | null;
}
