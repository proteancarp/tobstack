import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { ReportRequest, ConsentDecision, EvidenceRequest, HintRequest, HypothesisRequest, QueryRequest, StatusRequest } from "./types";

// Bootstrap runs once per page load; the session cookie is set by the response.
export function useBootstrap() {
  return useQuery({
    queryKey: ["bootstrap"],
    queryFn: api.bootstrap,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}

// Other queries wait for bootstrap so the cookie exists before they run.
export function useBrief(enabled: boolean) {
  return useQuery({ queryKey: ["brief"], queryFn: api.getBrief, enabled });
}

export function useSchema(enabled: boolean) {
  return useQuery({ queryKey: ["schema"], queryFn: api.getSchema, enabled });
}

export function useQueryHistory(enabled: boolean) {
  return useQuery({ queryKey: ["queries"], queryFn: api.listQueries, enabled });
}

export function useSubmitQuery() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: QueryRequest) => api.submitQuery(body),
    onSuccess: () => client.invalidateQueries({ queryKey: ["queries"] }),
  });
}

export function useReasoningGraph(enabled: boolean) {
  return useQuery({ queryKey: ["graph"], queryFn: api.getGraph, enabled });
}

function useGraphMutation<V, R>(fn: (v: V) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => client.invalidateQueries({ queryKey: ["graph"] }),
  });
}

export const useCreateHypothesis = () => useGraphMutation(api.createHypothesis);
export const useLinkEvidence = () =>
  useGraphMutation((v: { id: string; body: EvidenceRequest }) => api.linkEvidence(v.id, v.body));
export const useChangeStatus = () =>
  useGraphMutation((v: { id: string; body: StatusRequest }) => api.changeStatus(v.id, v.body));
export const useRevise = () =>
  useGraphMutation((v: { id: string; body: HypothesisRequest }) => api.revise(v.id, v.body));
export const useBranch = () =>
  useGraphMutation((v: { id: string; body: HypothesisRequest }) => api.branch(v.id, v.body));

export function useAssistanceLevels(enabled: boolean) {
  return useQuery({ queryKey: ["assistance"], queryFn: api.getAssistanceLevels, enabled });
}

export function useRequestHint() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: HintRequest) => api.requestHint(body),
    onSuccess: () => client.invalidateQueries({ queryKey: ["assistance"] }),
  });
}

export function useConsent(enabled: boolean) {
  return useQuery({ queryKey: ["consent"], queryFn: api.getConsent, enabled });
}

export function useSetConsent() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (decision: ConsentDecision) => api.setConsent(decision),
    onSuccess: () => client.invalidateQueries({ queryKey: ["consent"] }),
  });
}

export function useChallenges(enabled: boolean) {
  return useQuery({ queryKey: ["challenges"], queryFn: api.listChallenges, enabled });
}

export function useRequestChallenge() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (nodeId: string) => api.requestChallenge(nodeId),
    onSuccess: () => client.invalidateQueries({ queryKey: ["challenges"] }),
  });
}

export function useReportCandidates(enabled: boolean) {
  return useQuery({ queryKey: ["report-candidates"], queryFn: api.getCandidates, enabled });
}

export function useLatestReport(enabled: boolean) {
  return useQuery({ queryKey: ["report-latest"], queryFn: api.getLatestReport, enabled });
}

export function useSubmitReport() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: ReportRequest) => api.submitReport(body),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["report-latest"] });
      client.invalidateQueries({ queryKey: ["assistance"] });
      client.invalidateQueries({ queryKey: ["transfer-status"] });
    },
  });
}

export function useTransferStatus(enabled: boolean) {
  return useQuery({ queryKey: ["transfer-status"], queryFn: api.getTransferStatus, enabled });
}

export function useTransferAttempts(enabled: boolean) {
  return useQuery({ queryKey: ["transfer-attempts"], queryFn: api.getTransferAttempts, enabled });
}

export function useStartTransfer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => api.startTransfer(),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["transfer-status"] });
      client.invalidateQueries({ queryKey: ["assistance"] });
    },
  });
}

export function useSubmitTransferAnswer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (sql: string) => api.submitTransferAnswer(sql),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["transfer-status"] });
      client.invalidateQueries({ queryKey: ["transfer-attempts"] });
      client.invalidateQueries({ queryKey: ["queries"] });
    },
  });
}

export function useSummary(enabled: boolean) {
  return useQuery({ queryKey: ["summary"], queryFn: api.getSummary, enabled, staleTime: 0 });
}
