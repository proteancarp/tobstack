import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useQueryHistory, useReasoningGraph, useSubmitQuery } from "../api/hooks";
import HintPanel from "../components/HintPanel";
import { HYPOTHESIS_TYPES } from "../components/ReasoningGraphView";
import QueryRecordView from "../components/QueryRecordView";
import SqlEditor from "../components/SqlEditor";
import { useReady } from "./useReady";

export default function InvestigatePage() {
  const ready = useReady();
  const [text, setText] = useState("SELECT * FROM case_data.orders LIMIT 10");
  const [viewId, setViewId] = useState<string | null>(null);
  const submit = useSubmitQuery();
  const graph = useReasoningGraph(ready);
  const [promptDismissed, setPromptDismissed] = useState(false);
  const hasHypothesis = graph.data?.nodes.some((n) => HYPOTHESIS_TYPES.includes(n.node_type)) ?? true;
  const showPrompt = !promptDismissed && graph.isSuccess && !hasHypothesis && submit.isSuccess;
  const history = useQueryHistory(ready);
  const detail = useQuery({
    queryKey: ["query", viewId],
    queryFn: () => api.getQuery(viewId!),
    enabled: ready && viewId !== null,
  });

  const run = (sqlText: string) => {
    if (!sqlText.trim() || submit.isPending) return;
    setViewId(null);
    submit.mutate({ sql_text: sqlText });
  };
  const shown = viewId ? detail.data : submit.data;

  return (
    <section>
      <h2>Investigate</h2>
      <p>
        Write a read-only SELECT over the case data. Press Ctrl/Cmd+Enter or use Run. Tab moves
        focus out of the editor. See the <Link to="/schema">schema</Link> for tables and columns:
        customers, orders, order_items, refunds.
      </p>
      <h3>SQL query</h3>
      <SqlEditor value={text} onChange={setText} onRun={() => run(text)} label="SQL query" />
      <p>
        <button type="button" onClick={() => run(text)} disabled={submit.isPending}>
          {submit.isPending ? "Running…" : "Run"}
        </button>
      </p>
      {submit.isError && (
        <p role="alert" className="notice error">
          The query could not be submitted. Check your connection and run it again.
        </p>
      )}
      {showPrompt && (
        <div role="region" aria-label="Hypothesis prompt" className="notice">
          <p>
            You have run a query without recording a hypothesis. Writing down what you expect to
            find makes the results easier to interpret.
          </p>
          <p>
            <Link to="/hypothesise">Record a hypothesis</Link>{" "}
            <button type="button" onClick={() => setPromptDismissed(true)}>
              Dismiss and continue
            </button>
          </p>
          <p className="muted">You will still need a hypothesis before submitting your report.</p>
        </div>
      )}
      {viewId && detail.isLoading && <p role="status">Loading record…</p>}
      {shown && <QueryRecordView record={shown} />}

      <h3>History</h3>
      <p className="muted">
        Link a query to a hypothesis from the <Link to="/hypothesise">Hypothesise</Link> page.
      </p>
      {history.data && history.data.items.length === 0 && <p>No queries yet.</p>}
      <ol aria-label="Query history">
        {history.data?.items.map((r) => (
          <li key={r.id}>
            <code>{r.query_text.length > 80 ? `${r.query_text.slice(0, 80)}…` : r.query_text}</code>{" "}
            <span className="muted">
              {new Date(r.submitted_at).toLocaleTimeString()} · {r.outcome.replace("_", " ")} · audit{" "}
              {r.audit.outcome.replace("_", " ")}
            </span>{" "}
            <button type="button" onClick={() => setViewId(r.id)} aria-label={`View record ${r.id}`}>
              View
            </button>{" "}
            <button
              type="button"
              onClick={() => {
                setText(r.query_text);
                run(r.query_text);
              }}
              aria-label={`Rerun query ${r.id}`}
            >
              Rerun
            </button>
          </li>
        ))}
      </ol>
      <HintPanel phase="investigation" stage="investigate" ready={ready} />
    </section>
  );
}
