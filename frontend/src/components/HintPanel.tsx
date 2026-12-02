import { useState } from "react";
import { ApiError } from "../api/client";
import { useAssistanceLevels, useRequestHint } from "../api/hooks";
import type { HintPhase } from "../api/types";

const TIERS = [
  { tier: 1, name: "Nudge" },
  { tier: 2, name: "Direction" },
  { tier: 3, name: "Near-explicit" },
];

interface Props {
  phase: HintPhase;
  stage: string;
  ready: boolean;
}

// Reusable per-stage hint control. Later stages (challenge, report, transfer) reuse it.
export default function HintPanel({ phase, stage, ready }: Props) {
  const levels = useAssistanceLevels(ready);
  const request = useRequestHint();
  const [tier, setTier] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const revealed = (levels.data?.[phase]?.hints ?? []).filter((h) => h.stage === stage);
  const revealedTiers = new Set(revealed.map((h) => h.tier));
  const remaining = TIERS.filter((t) => !revealedTiers.has(t.tier));

  const ask = (requested?: number) => {
    setMessage(null);
    setError(null);
    request.mutate(
      { phase, stage, ...(requested ? { requested_tier: requested } : {}) },
      {
        onSuccess: (r) => {
          if (r.no_more_hints) setMessage(r.message ?? "There are no more hints for this stage.");
        },
        onError: (e) =>
          setError(
            e instanceof ApiError && e.status !== 500
              ? e.message
              : "The hint could not be loaded. Check your connection and try again.",
          ),
      },
    );
  };

  const higher = Number(tier) > (remaining[0]?.tier ?? 1);

  return (
    <section aria-label="Hints" className="hint-panel">
      <h3>Hints</h3>
      <p className="muted">
        Hints are optional. Each one you reveal is recorded and affects your assistance level.
      </p>
      <ol aria-label="Hint tiers">
        {TIERS.map((t) => (
          <li key={t.tier}>
            Tier {t.tier} ({t.name}): {revealedTiers.has(t.tier) ? "revealed" : "not revealed"}
          </li>
        ))}
      </ol>
      <p>
        <button type="button" onClick={() => ask()} disabled={request.isPending || remaining.length === 0}>
          Request a hint
        </button>
      </p>
      {remaining.length > 1 && (
        <p>
          <label htmlFor={`tier-${phase}-${stage}`}>Request a specific tier</label>{" "}
          <select id={`tier-${phase}-${stage}`} value={tier} onChange={(e) => setTier(e.target.value)}>
            <option value="">Choose a tier</option>
            {remaining.map((t) => (
              <option key={t.tier} value={t.tier}>
                Tier {t.tier} ({t.name})
              </option>
            ))}
          </select>{" "}
          <button type="button" onClick={() => ask(Number(tier))} disabled={!tier || request.isPending}>
            {tier ? `Request tier ${tier}` : "Request tier"}
          </button>
        </p>
      )}
      {higher && (
        <p role="note" className="notice">
          Higher tiers give more away and count as heavier assistance.
        </p>
      )}
      {message && <p role="status">{message}</p>}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      <h4>Revealed hints</h4>
      {revealed.length === 0 ? (
        <p className="muted">No hints revealed for this stage yet.</p>
      ) : (
        <ul aria-label="Revealed hints">
          {revealed.map((h) => (
            <li key={h.hint_id}>
              <strong>Tier {h.tier}:</strong> {h.text}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
