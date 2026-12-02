import { useState } from "react";
import type { Confidence, HypothesisRequest } from "../api/types";

interface Props {
  idPrefix: string;
  submitLabel: string;
  initial?: Partial<HypothesisRequest>;
  pending?: boolean;
  error?: string | null;
  onSubmit: (value: HypothesisRequest) => Promise<unknown> | void;
}

const CONFIDENCES: Confidence[] = ["Low", "Medium", "High"];

// Shared by create, revise and branch. Requirement 6.1: claim, rationale and confidence required.
export default function HypothesisForm({ idPrefix, submitLabel, initial, pending, error, onSubmit }: Props) {
  const [claim, setClaim] = useState(initial?.claim ?? "");
  const [rationale, setRationale] = useState(initial?.rationale ?? "");
  const [confidence, setConfidence] = useState<Confidence | "">(initial?.confidence ?? "");
  const [problem, setProblem] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const missing = [
      !claim.trim() && "a claim",
      !rationale.trim() && "a rationale",
      !confidence && "a confidence level",
    ].filter(Boolean);
    if (missing.length) {
      setProblem(`Please provide ${missing.join(", ")} before saving.`);
      return;
    }
    setProblem(null);
    try {
      await onSubmit({ claim: claim.trim(), rationale: rationale.trim(), confidence });
      setClaim("");
      setRationale("");
      setConfidence("");
    } catch {
      /* the server message is shown through the error prop */
    }
  };

  const shown = problem ?? error ?? null;
  return (
    <form onSubmit={submit} className="stack" noValidate>
      <p>
        <label htmlFor={`${idPrefix}-claim`}>Claim</label>
        <br />
        <textarea id={`${idPrefix}-claim`} rows={2} value={claim} onChange={(e) => setClaim(e.target.value)} />
      </p>
      <p>
        <label htmlFor={`${idPrefix}-rationale`}>Rationale</label>
        <br />
        <textarea
          id={`${idPrefix}-rationale`}
          rows={2}
          value={rationale}
          onChange={(e) => setRationale(e.target.value)}
        />
      </p>
      <p>
        <label htmlFor={`${idPrefix}-confidence`}>Confidence</label>
        <br />
        <select
          id={`${idPrefix}-confidence`}
          value={confidence}
          onChange={(e) => setConfidence(e.target.value as Confidence | "")}
        >
          <option value="">Select confidence</option>
          {CONFIDENCES.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
      </p>
      {shown && <p role="alert" className="notice error">{shown}</p>}
      <p>
        <button type="submit" disabled={pending}>{submitLabel}</button>
      </p>
    </form>
  );
}
