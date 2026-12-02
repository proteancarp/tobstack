import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import {
  useStartTransfer,
  useSubmitTransferAnswer,
  useTransferAttempts,
  useTransferStatus,
} from "../api/hooks";
import HintPanel from "../components/HintPanel";
import QueryRecordView from "../components/QueryRecordView";
import SqlEditor from "../components/SqlEditor";
import { useReady } from "./useReady";

const STARTER = "SELECT customer_segment, 0 AS net_revenue FROM case_data.customers LIMIT 3";

export default function TransferPage() {
  const ready = useReady();
  const status = useTransferStatus(ready);
  const attempts = useTransferAttempts(ready && (status.data?.started ?? false));
  const start = useStartTransfer();
  const submit = useSubmitTransferAnswer();
  const [confirming, setConfirming] = useState(false);
  const [text, setText] = useState(STARTER);
  const [startError, setStartError] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const s = status.data;
  if (!s) {
    return (
      <section>
        <h2>Transfer challenge</h2>
        {status.isError ? (
          <p role="alert" className="notice error">
            The transfer challenge could not be loaded. Check your connection and reload the page.
          </p>
        ) : (
          <p>Loading…</p>
        )}
      </section>
    );
  }

  const confirmStart = () => {
    setStartError(null);
    start.mutate(undefined, {
      onSuccess: () => setConfirming(false),
      onError: (e) =>
        setStartError(
          e instanceof ApiError && e.status === 409
            ? e.message
            : "The transfer challenge could not be started. Check your connection and try again.",
        ),
    });
  };

  const run = () => {
    if (!text.trim() || submit.isPending) return;
    setSubmitError(null);
    submit.mutate(text, {
      onError: (e) =>
        setSubmitError(
          e instanceof ApiError && e.status === 409
            ? e.message
            : "Your answer could not be submitted. Check your connection and try again.",
        ),
    });
  };

  const result = submit.data;
  const attemptCount = result?.attempt_count ?? s.attempt_count;

  return (
    <section>
      <h2>Transfer challenge</h2>
      <h3>Question</h3>
      <p>{s.question}</p>
      <p>
        Your result must have exactly one row for each of Consumer, Business and Wholesale, and
        exactly two fields, in this order:{" "}
        {s.required_fields.map((f, i) => (
          <span key={f}>
            {i > 0 && ", "}
            <code>{f}</code>
          </span>
        ))}
        . Net revenue is in integer cents.
      </p>

      {!s.unlocked && (
        <div role="region" aria-label="Transfer locked" className="notice">
          <p>{s.locked_message}</p>
          <p>
            Go to the <Link to="/report">Report</Link> page.
          </p>
        </div>
      )}

      {s.unlocked && !s.started && (
        <div role="region" aria-label="Start transfer challenge">
          {!confirming ? (
            <button type="button" onClick={() => setConfirming(true)}>
              Start the transfer challenge
            </button>
          ) : (
            <div className="notice" role="group" aria-label="Confirm start">
              <p>
                Starting the transfer challenge begins its separate assistance record. Hints you
                use here are recorded apart from your investigation hints.
              </p>
              <button type="button" onClick={confirmStart} disabled={start.isPending}>
                Confirm and start
              </button>{" "}
              <button type="button" onClick={() => setConfirming(false)}>
                Cancel
              </button>
            </div>
          )}
          {startError && (
            <p role="alert" className="notice error">
              {startError}
            </p>
          )}
        </div>
      )}

      {s.started && (
        <>
          <h3>Your answer</h3>
          <SqlEditor value={text} onChange={setText} onRun={run} label="Transfer answer SQL" />
          <p>
            <button type="button" onClick={run} disabled={submit.isPending}>
              {submit.isPending ? "Submitting…" : "Submit answer"}
            </button>
          </p>
          {submitError && (
            <p role="alert" className="notice error">
              {submitError}
            </p>
          )}
          <p role="group" aria-label="Attempt count">
            Attempts: <strong>{attemptCount}</strong>
          </p>
          {result && (
            <section aria-label="Transfer outcome">
              <h3>Outcome: {result.outcome.replace(/_/g, " ")}</h3>
              <p role="status">{result.message}</p>
              {result.structural_issues.length > 0 && (
                <ul aria-label="Structural issues">
                  {result.structural_issues.map((m, i) => (
                    <li key={i}>{m}</li>
                  ))}
                </ul>
              )}
              {result.differing_segments.length > 0 && (
                <p>
                  Segments that differ: <strong>{result.differing_segments.join(", ")}</strong>.
                  The correct values are not shown.
                </p>
              )}
              <QueryRecordView record={result.execution} />
            </section>
          )}
          <h3>Previous attempts</h3>
          {(attempts.data?.items.length ?? 0) === 0 ? (
            <p className="muted">No attempts yet.</p>
          ) : (
            <ol aria-label="Attempts">
              {attempts.data!.items.map((a) => (
                <li key={a.id}>
                  {a.outcome.replace(/_/g, " ")}
                  {a.differing_segments.length > 0 && ` (differing: ${a.differing_segments.join(", ")})`}
                </li>
              ))}
            </ol>
          )}
          <HintPanel phase="transfer" stage="transfer" ready={ready} />
        </>
      )}
    </section>
  );
}
