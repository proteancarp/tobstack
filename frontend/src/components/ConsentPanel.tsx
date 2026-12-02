import { useConsent, useSetConsent } from "../api/hooks";

const STATE_TEXT: Record<string, string> = {
  not_given: "You have not been asked yet. Nothing has been sent.",
  granted: "You have agreed. Challenges may be written by an external AI provider.",
  declined: "You declined. Challenges are scripted and nothing is sent.",
  withdrawn: "You withdrew consent. Challenges are scripted and nothing is sent.",
};

// Requirement 12.8: the notice is shown before any consent control.
export default function ConsentPanel({ ready }: { ready: boolean }) {
  const consent = useConsent(ready);
  const set = useSetConsent();
  const data = consent.data;
  if (!data) return null;

  if (!data.ai_available) {
    return (
      <section aria-label="AI consent" className="consent-panel">
        <h3>AI challenges</h3>
        <p>
          AI-written challenges are not available in this lab right now. Challenges are scripted
          and are written from your own hypotheses and queries. No consent is needed and nothing
          is sent anywhere.
        </p>
      </section>
    );
  }

  const n = data.notice;
  return (
    <section aria-label="AI consent" className="consent-panel">
      <h3>AI challenges and your consent</h3>
      <div role="note" aria-label="What would be sent">
        <p>
          <strong>{n.statement}</strong>
        </p>
        <p>If you agree, this is what would be sent to {n.recipient}:</p>
        <ul aria-label="Information that would be sent">
          {n.what_is_sent.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
        <p>Never sent:</p>
        <ul aria-label="Information never sent">
          {n.not_sent.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
        <p>Purpose: {n.purpose}</p>
      </div>
      <p role="status">Current choice: {STATE_TEXT[data.state]}</p>
      <p>
        <button type="button" onClick={() => set.mutate("grant")} disabled={set.isPending || data.state === "granted"}>
          Agree to send
        </button>{" "}
        <button type="button" onClick={() => set.mutate("decline")} disabled={set.isPending || data.state === "declined"}>
          Decline
        </button>{" "}
        <button type="button" onClick={() => set.mutate("withdraw")} disabled={set.isPending || data.state !== "granted"}>
          Withdraw consent
        </button>
      </p>
      {set.isError && (
        <p role="alert" className="notice error">
          Your choice could not be saved. Check your connection and try again.
        </p>
      )}
    </section>
  );
}
