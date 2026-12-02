import type {
  BootstrapResponse,
  BriefResponse,
  QueryHistoryResponse,
  QueryRecordDetail,
  QueryRecordSummary,
  QueryRequest,
  SchemaResponse,
  EvidenceRequest,
  EvidenceResponse,
  GraphOut,
  HypothesisRequest,
  NodeOut,
  StatusRequest,
  HintRequest,
  HintResponse,
  AssistanceLevelsOut,
  ConsentDecision,
  ConsentOut,
  ChallengeOut,
  ChallengeList,
  CandidatesOut,
  ReportOut,
  ReportRequest,
  TransferStatusOut,
  TransferStartOut,
  TransferAnswerOut,
  TransferAttemptsOut,
  SummaryOut,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = init?.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    headers["X-Tobstack-CSRF"] = "1";
  }
  const response = await fetch(path, { ...init, method, headers, credentials: "same-origin" });
  if (!response.ok) {
    if (response.status === 422 || response.status === 409) {
      const data = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      if (data && typeof data.detail === "string") throw new ApiError(response.status, data.detail);
    }
    throw new ApiError(response.status, `Request failed with status ${response.status}.`);
  }
  return (await response.json()) as T;
}

function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) });
}

export const api = {
  bootstrap: () => post<BootstrapResponse>("/api/session/bootstrap", {}),
  getBrief: () => request<BriefResponse>("/api/case/brief"),
  getSchema: () => request<SchemaResponse>("/api/case/schema"),
  submitQuery: (body: QueryRequest) => post<QueryRecordDetail>("/api/queries", body),
  listQueries: () => request<QueryHistoryResponse>("/api/queries"),
  getQuery: (id: string) => request<QueryRecordDetail>(`/api/queries/${encodeURIComponent(id)}`),
  getGraph: () => request<GraphOut>("/api/reasoning-graph"),
  createHypothesis: (b: HypothesisRequest) => post<NodeOut>("/api/hypotheses", b),
  linkEvidence: (id: string, b: EvidenceRequest) =>
    post<EvidenceResponse>(`/api/hypotheses/${encodeURIComponent(id)}/evidence`, b),
  changeStatus: (id: string, b: StatusRequest) =>
    post<NodeOut>(`/api/hypotheses/${encodeURIComponent(id)}/status`, b),
  revise: (id: string, b: HypothesisRequest) =>
    post<NodeOut>(`/api/hypotheses/${encodeURIComponent(id)}/revise`, b),
  branch: (id: string, b: HypothesisRequest) =>
    post<NodeOut>(`/api/hypotheses/${encodeURIComponent(id)}/branch`, b),
  requestHint: (b: HintRequest) => post<HintResponse>("/api/hints", b),
  getAssistanceLevels: () => request<AssistanceLevelsOut>("/api/assistance-levels"),
  getConsent: () => request<ConsentOut>("/api/consent"),
  setConsent: (decision: ConsentDecision) => post<ConsentOut>("/api/consent", { decision }),
  requestChallenge: (node_id: string) => post<ChallengeOut>("/api/challenges", { node_id }),
  listChallenges: () => request<ChallengeList>("/api/challenges"),
  getCandidates: () => request<CandidatesOut>("/api/report/candidates"),
  submitReport: (b: ReportRequest) => post<ReportOut>("/api/report", b),
  getTransferStatus: () => request<TransferStatusOut>("/api/transfer/status"),
  startTransfer: () => post<TransferStartOut>("/api/transfer/start", {}),
  submitTransferAnswer: (sql: string) => post<TransferAnswerOut>("/api/transfer/answer", { sql }),
  getTransferAttempts: () => request<TransferAttemptsOut>("/api/transfer/attempts"),
  getSummary: () => request<SummaryOut>("/api/summary"),
  getLatestReport: async (): Promise<ReportOut | null> => {
    try {
      return await request<ReportOut>("/api/report/latest");
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return null;
      throw e;
    }
  },
};

export type { QueryRecordSummary };
