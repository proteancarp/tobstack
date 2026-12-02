import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import {
  useLatestReport, useQueryHistory, useReasoningGraph, useReportCandidates, useSubmitReport,
} from "../api/hooks";
import type { ReportOut } from "../api/types";
import { levelLabel } from "../components/AssistanceIndicator";
import HintPanel from "../components/HintPanel";
import { HYPOTHESIS_TYPES } from "../components/ReasoningGraphView";
import { useReady } from "./useReady";

export function dollars(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(cents);
  return `${sign}$${Math.floor(abs / 100).toLocaleString("en-US")}.${String(abs % 100).padStart(2, "0")}`;
}

function recordLabel(r: { id: string; query_text: string; submitted_at: string; outcome: string }) {
  const q = r.query_text.replace(/\s+/g, " ").slice(0, 60);
  return `${new Date(r.submitted_at).toLocaleTimeString()} · ${r.outcome} · ${q}`;
}

function ReportResult({ report }: { report: ReportOut }) {
  const a = report.assistance;
  return (
    <section aria-label="Report result" className={report.outcome === "matched" ? "notice" : "notice error"}>
      <h3>Report result</h3>
      <p role="status">{report.message}</p>
      {report.outcome === "rejected_incomplete" && (
        <>
          <p>Missing items:</p>
          <ul aria-label="Missing items">
            {report.missing_items.map((m) => (
              <li key={m.code}>{m.label}</li>
            ))}
          </ul>
        </>
      )}
      {report.outcome !== "rejected_incomplete" && (
        <ul aria-label="Comparison">
          <li>
            Corrected figure:{" "}
            {report.figure_matches ? "matches." : "does not match. Recheck how you calculated it."}
          </li>
          <li>
            Selected cause:{" "}
            {report.cause_matches ? "matches." : "does not match. Revisit your evidence."}
          </li>
        </ul>
      )}
      {report.revealed && (
        <div role="region" aria-label="Reconciliation reveal">
          <p>
            Reconciliation: <strong>{dollars(report.revealed.reconciliation_minor_units)}</strong> (
            {report.revealed.reconciliation_minor_units} cents)
          </p>
          <p>
            Discrepancy: <strong>{dollars(report.revealed.discrepancy_minor_units)}</strong> (
            {report.revealed.discrepancy_minor_units} cents)
          </p>
        </div>
      )}
      <h4>Assistance</h4>
      <p>
        Investigation assistance: <strong>{levelLabel(a.investigation_level)}</strong>
      </p>
      {a.investigation_hints.length === 0 ? (
        <p className="muted">No investigation hints used.</p>
      ) : (
        <ul aria-label="Investigation hints used">
          {a.investigation_hints.map((h) => (
            <li key={h.hint_id}>
              Tier {h.tier} hint ({h.stage})
            </li>
          ))}
        </ul>
      )}
      <p>
        Transfer assistance: <strong>{levelLabel(a.transfer_level)}</strong>
      </p>
      <p className="no-print">
        <a href="/api/report/latest/export" download="root-cause-report.txt">
          Download report (text)
        </a>{" "}
        <button type="button" onClick={() => window.print()}>
          Print report
        </button>
      </p>
    </section>
  );
}

export default function ReportPage() {
  const ready = useReady();
  const graph = useReasoningGraph(ready);
  const history = useQueryHistory(ready);
  const candidates = useReportCandidates(ready);
  const latest = useLatestReport(ready);
  const submit = useSubmitReport();

  const [cause, setCause] = useState("");
  const [explanation, setExplanation] = useState("");
  const [supporting, setSupporting] = useState<string[]>([]);
  const [figureText, setFigureText] = useState("");
  const [distractors, setDistractors] = useState<Record<string, { execution_id: string; note: string }>>({});
  const [error, setError] = useState<string | null>(null);

  const hypotheses = (graph.data?.nodes ?? []).filter((n) => HYPOTHESIS_TYPES.includes(n.node_type));
  const records = (history.data?.items ?? []).filter((r) => r.outcome === "success");
  const causes = candidates.data?.causes ?? [];
  const distractorIds = candidates.data?.distractor_ids ?? [];
  const labelOf = (id: string) => causes.find((c) => c.id === id)?.label ?? id;
  const figure = figureText === "" ? null : Number(figureText);
  const report = submit.data ?? latest.data ?? null;

  const setDistractor = (id: string, patch: Partial<{ execution_id: string; note: string }>) =>
    setDistractors((d) => ({ ...d, [id]: { ...{ execution_id: "", note: "" }, ...d[id], ...patch } }));

  const send = () => {
    setError(null);
    submit.mutate(
      {
        selected_cause: cause || null,
        explanation: explanation.trim() || null,
        supporting_execution_ids: supporting,
        corrected_figure_minor_units: figure,
        distractor_evidence: Object.fromEntries(
          distractorIds.map((id) => [
            id,
            {
              execution_id: distractors[id]?.execution_id || null,
              note: distractors[id]?.note.trim() || null,
            },
          ]),
        ),
      },
      {
        onError: (e) =>
          setError(
            e instanceof ApiError && e.status === 404
              ? "One of the queries you cited could not be found. Pick it again from your history."
              : e instanceof ApiError && e.status !== 500
                ? e.message
                : "The report could not be submitted. Check your connection and try again.",
          ),
      },
    );
  };

  return (
    <section>
      <h2>Report</h2>
      <p>
        State your conclusion and defend it with your own queries. You must also rule out every
        other candidate cause with evidence. You can submit again as often as you need.
      </p>
      {hypotheses.length === 0 ? (
        <p className="notice" role="status">
          You have not recorded a hypothesis yet. Record one on the{" "}
          <Link to="/hypothesise">Hypothesise</Link> page; the report requires it.
        </p>
      ) : (
        <p className="muted">
          Hypotheses recorded: {hypotheses.length}. Their final statuses are included in the report.
        </p>
      )}
      {records.length === 0 && (
        <p className="muted">
          No successful queries yet. Run some on the <Link to="/investigate">Investigate</Link> page
          to cite as evidence.
        </p>
      )}
      <form onSubmit={(e) => { e.preventDefault(); send(); }} aria-label="Root cause report">
        <p>
          <label htmlFor="report-cause">Selected cause</label>{" "}
          <select id="report-cause" value={cause} onChange={(e) => setCause(e.target.value)}>
            <option value="">Choose a cause</option>
            {causes.map((c) => (
              <option key={c.id} value={c.id}>{c.label}</option>
            ))}
          </select>
        </p>
        <p>
          <label htmlFor="report-explanation">Explanation</label>
          <br />
          <textarea id="report-explanation" rows={4} cols={70} value={explanation}
            onChange={(e) => setExplanation(e.target.value)} />
        </p>
        <fieldset>
          <legend>Supporting queries for your selected cause</legend>
          {records.length === 0 && <p className="muted">No queries available.</p>}
          {records.map((r) => (
            <div key={r.id}>
              <label>
                <input type="checkbox" checked={supporting.includes(r.id)}
                  onChange={(e) => setSupporting((s) => e.target.checked ? [...s, r.id] : s.filter((x) => x !== r.id))} />{" "}
                {recordLabel(r)}
              </label>
            </div>
          ))}
        </fieldset>
        <p>
          <label htmlFor="report-figure">Corrected net sales figure (integer cents)</label>{" "}
          <input id="report-figure" inputMode="numeric" value={figureText}
            onChange={(e) => setFigureText(e.target.value.replace(/[^0-9]/g, ""))} />{" "}
          <span aria-live="polite">{figure !== null ? `= ${dollars(figure)}` : "Enter whole cents, for example 1234500"}</span>
        </p>
        <fieldset>
          <legend>Ruling out the other causes</legend>
          <p className="muted">For each, pick a query and explain why it does not explain the discrepancy.</p>
          {distractorIds.map((id) => (
            <div key={id} role="group" aria-label={`Evidence against: ${labelOf(id)}`}>
              <p><strong>{labelOf(id)}</strong></p>
              <p>
                <label htmlFor={`d-rec-${id}`}>Query for this cause</label>{" "}
                <select id={`d-rec-${id}`} value={distractors[id]?.execution_id ?? ""}
                  onChange={(e) => setDistractor(id, { execution_id: e.target.value })}>
                  <option value="">Choose a query</option>
                  {records.map((r) => (
                    <option key={r.id} value={r.id}>{recordLabel(r)}</option>
                  ))}
                </select>
              </p>
              <p>
                <label htmlFor={`d-note-${id}`}>Interpretation note for this cause</label>
                <br />
                <textarea id={`d-note-${id}`} rows={2} cols={70} value={distractors[id]?.note ?? ""}
                  onChange={(e) => setDistractor(id, { note: e.target.value })} />
              </p>
            </div>
          ))}
        </fieldset>
        <p>
          <button type="submit" disabled={submit.isPending}>
            {submit.isPending ? "Submitting…" : "Submit report"}
          </button>
        </p>
        {error && <p role="alert" className="notice error">{error}</p>}
      </form>
      {report && <ReportResult report={report} />}
      <HintPanel phase="investigation" stage="report" ready={ready} />
    </section>
  );
}
