import { useSummary } from "../api/hooks";
import type { SummaryHint, SummaryPhase } from "../api/types";
import { useReady } from "./useReady";

const KIND_LABEL: Record<string, string> = {
  created: "Hypothesis recorded",
  revised: "Hypothesis revised",
  branched: "New branch started",
  supported: "Marked Supported",
  falsified: "Marked Falsified",
};

const REPORT_LABEL: Record<string, string> = {
  matched: "Matched",
  figure_mismatch: "Corrected figure did not match",
  cause_mismatch: "Selected cause did not match",
  both_mismatch: "Neither figure nor cause matched",
  rejected_incomplete: "Rejected as incomplete",
};

function HintList({ hints, label }: { hints: SummaryHint[]; label: string }) {
  if (hints.length === 0) return <p>No hints used.</p>;
  return (
    <ul aria-label={label}>
      {hints.map((h, i) => (
        <li key={`${h.hint_id}-${i}`}>
          Tier {h.tier} hint, stage {h.stage}
        </li>
      ))}
    </ul>
  );
}

function PhaseBlock({ title, phase }: { title: string; phase: SummaryPhase }) {
  return (
    <section aria-label={title}>
      <h3>{title}</h3>
      <p>
        Assistance level: <strong>{phase.level_label}</strong>
      </p>
      <HintList hints={phase.hints} label={`${title} hints`} />
    </section>
  );
}

export default function SummaryPage() {
  const ready = useReady();
  const q = useSummary(ready);
  const s = q.data;
  if (!s) {
    return (
      <section>
        <h2>Completion summary</h2>
        {q.isError ? (
          <p role="alert" className="notice error">
            The summary could not be loaded. Check your connection and reload the page.
          </p>
        ) : (
          <p>Loading…</p>
        )}
      </section>
    );
  }
  const t = s.transfer;
  return (
    <section>
      <h2>Completion summary</h2>
      <p className="muted">
        This is the completion summary of your investigation. You can open it at any time, and it
        updates as you work.
      </p>

      <h3>Reasoning evolution</h3>
      {s.timeline.length === 0 ? (
        <p>No hypotheses recorded yet.</p>
      ) : (
        <ol aria-label="Reasoning timeline">
          {s.timeline.map((e, i) => (
            <li key={i}>
              <time dateTime={e.at}>{new Date(e.at).toLocaleString()}</time>:{" "}
              <strong>{KIND_LABEL[e.kind] ?? e.kind}</strong>
              {e.claim ? <> — {e.claim}</> : null}
            </li>
          ))}
        </ol>
      )}

      <h3>Hypothesis counts</h3>
      <ul aria-label="Hypothesis counts">
        <li>Hypotheses: {s.hypothesis_count}</li>
        <li>Falsified: {s.falsified_count}</li>
        <li>Revised: {s.revised_count}</li>
      </ul>

      <h3>Report</h3>
      <p>
        Latest report:{" "}
        {s.report_outcome ? (REPORT_LABEL[s.report_outcome] ?? s.report_outcome) : "No report submitted yet"}
      </p>

      <PhaseBlock title="Investigation" phase={s.investigation} />

      {t.outcome === "not_attempted" ? (
        <section aria-label="Transfer">
          <h3>Transfer</h3>
          <p>
            Assistance level: <strong>Not attempted</strong>
          </p>
        </section>
      ) : (
        <>
          <PhaseBlock title="Transfer" phase={t} />
          <p>
            Transfer outcome:{" "}
            <strong>{t.outcome === "matched" ? "Matched" : "In progress, not yet matched"}</strong>
            {t.attempt_count != null ? ` (${t.attempt_count} attempt${t.attempt_count === 1 ? "" : "s"})` : null}
          </p>
        </>
      )}
    </section>
  );
}
