import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "../api/client";
import { useChallenges, useReasoningGraph, useRequestChallenge } from "../api/hooks";
import ConsentPanel from "../components/ConsentPanel";
import HintPanel from "../components/HintPanel";
import { HYPOTHESIS_TYPES, nodeLabel, nodeStatus } from "../components/ReasoningGraphView";
import { useReady } from "./useReady";

export default function ChallengePage() {
  const ready = useReady();
  const graph = useReasoningGraph(ready);
  const challenges = useChallenges(ready);
  const request = useRequestChallenge();
  const [nodeId, setNodeId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const nodes = (graph.data?.nodes ?? []).filter((n) => HYPOTHESIS_TYPES.includes(n.node_type));
  const labelFor = (id: string) => {
    const n = nodes.find((x) => x.id === id);
    return n ? nodeLabel(n) : "a hypothesis";
  };

  const ask = () => {
    setError(null);
    request.mutate(nodeId, {
      onError: (e) =>
        setError(
          e instanceof ApiError && e.status !== 500
            ? e.status === 404
              ? "That hypothesis could not be found. Pick another one."
              : e.message
            : "The challenge could not be created. Check your connection and try again.",
        ),
    });
  };

  const items = [...(challenges.data?.items ?? [])].reverse();

  return (
    <section>
      <h2>Challenge</h2>
      <p>
        A challenge is a question about your own reasoning, built from a hypothesis and the queries
        you linked to it. It never says whether you are right. Challenges are not hints and do not
        change your assistance level.
      </p>
      <ConsentPanel ready={ready} />
      <form onSubmit={(e) => { e.preventDefault(); ask(); }} aria-label="Request a challenge">
        {nodes.length === 0 ? (
          <p>
            Record a hypothesis first on the <Link to="/hypothesise">Hypothesise</Link> page, then
            come back here.
          </p>
        ) : (
          <p>
            <label htmlFor="challenge-node">Hypothesis to challenge</label>{" "}
            <select id="challenge-node" value={nodeId} onChange={(e) => setNodeId(e.target.value)}>
              <option value="">Choose a hypothesis</option>
              {nodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {nodeLabel(n)} ({nodeStatus(n)})
                </option>
              ))}
            </select>{" "}
            <button type="submit" disabled={!nodeId || request.isPending}>
              Challenge my reasoning
            </button>
          </p>
        )}
        {error && (
          <p role="alert" className="notice error">
            {error}
          </p>
        )}
      </form>
      <h3>Your challenges</h3>
      {items.length === 0 ? (
        <p className="muted">No challenges yet.</p>
      ) : (
        <ul aria-label="Challenges">
          {items.map((c) => (
            <li key={c.id}>
              <p>
                <strong>{c.label}</strong> challenge on: {labelFor(c.node_id)}
              </p>
              <blockquote>{c.question}</blockquote>
              {c.note && <p className="muted">{c.note}</p>}
              {c.evidence_refs.length > 0 && (
                <p className="muted">Based on: {c.evidence_refs.map((r) => r.label).join(", ")}</p>
              )}
            </li>
          ))}
        </ul>
      )}
      <HintPanel phase="investigation" stage="challenge" ready={ready} />
    </section>
  );
}
