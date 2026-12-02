import { useCallback, useState } from "react";
import {
  useBranch, useChangeStatus, useCreateHypothesis, useLinkEvidence, useReasoningGraph, useRevise,
} from "../api/hooks";
import type { Confidence, GraphNode, QueryRecordSummary } from "../api/types";
import HypothesisForm from "./HypothesisForm";
import ReasoningGraphView, { HYPOTHESIS_TYPES, describeNode, nodeLabel, nodeStatus } from "./ReasoningGraphView";

const errText = (e: unknown) => (e instanceof Error ? e.message : null);
const short = (t: string) => (t.length > 60 ? `${t.slice(0, 60)}…` : t);

function LinkEvidenceForm({ node, records }: { node: GraphNode; records: QueryRecordSummary[] }) {
  const link = useLinkEvidence();
  const [ids, setIds] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (ids.length === 0 || !note.trim()) {
      setProblem("Choose at least one query and write a note explaining what it shows.");
      return;
    }
    setProblem(null);
    try {
      await link.mutateAsync({ id: node.id, body: { execution_record_ids: ids, note: note.trim() } });
      setIds([]);
      setNote("");
    } catch { /* shown below */ }
  };
  const shown = problem ?? errText(link.error);
  return (
    <form onSubmit={submit} aria-label="Link evidence" noValidate>
      <h4>Link evidence</h4>
      {records.length === 0 ? (
        <p>Run a query on the Investigate page first, then link it here.</p>
      ) : (
        <fieldset>
          <legend>Queries to link</legend>
          {records.map((r) => (
            <div key={r.id}>
              <label>
                <input
                  type="checkbox"
                  checked={ids.includes(r.id)}
                  onChange={(e) => setIds(e.target.checked ? [...ids, r.id] : ids.filter((i) => i !== r.id))}
                />{" "}
                {short(r.query_text)} <span className="muted">({r.outcome.replace("_", " ")})</span>
              </label>
            </div>
          ))}
        </fieldset>
      )}
      <p>
        <label htmlFor={`note-${node.id}`}>Note</label>
        <br />
        <textarea id={`note-${node.id}`} rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
      </p>
      {shown && <p role="alert" className="notice error">{shown}</p>}
      <p><button type="submit" disabled={link.isPending}>Link evidence</button></p>
    </form>
  );
}

function StatusForm({ node }: { node: GraphNode }) {
  const change = useChangeStatus();
  const [status, setStatus] = useState<"Supported" | "Falsified">("Supported");
  const [linkIds, setLinkIds] = useState<string[]>([]);
  const [interpretation, setInterpretation] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await change.mutateAsync({
        id: node.id, body: { status, evidence_link_ids: linkIds, interpretation },
      });
      setLinkIds([]);
      setInterpretation("");
    } catch { /* shown below */ }
  };
  return (
    <form onSubmit={submit} aria-label="Change status" noValidate>
      <h4>Change status</h4>
      <p>
        <label htmlFor={`status-${node.id}`}>New status</label>
        <br />
        <select id={`status-${node.id}`} value={status}
          onChange={(e) => setStatus(e.target.value as "Supported" | "Falsified")}>
          <option value="Supported">Supported</option>
          <option value="Falsified">Falsified</option>
        </select>
      </p>
      <fieldset>
        <legend>Evidence supporting this decision</legend>
        {node.evidence_links.length === 0 && <p>No evidence linked yet.</p>}
        {node.evidence_links.map((l) => (
          <div key={l.id}>
            <label>
              <input
                type="checkbox"
                checked={linkIds.includes(l.id)}
                onChange={(e) => setLinkIds(e.target.checked ? [...linkIds, l.id] : linkIds.filter((i) => i !== l.id))}
              />{" "}
              {short(l.note)}
            </label>
          </div>
        ))}
      </fieldset>
      <p>
        <label htmlFor={`interp-${node.id}`}>Interpretation</label>
        <br />
        <textarea id={`interp-${node.id}`} rows={2} value={interpretation}
          onChange={(e) => setInterpretation(e.target.value)} />
      </p>
      {change.isError && <p role="alert" className="notice error">{errText(change.error)}</p>}
      <p><button type="submit" disabled={change.isPending}>Change status</button></p>
    </form>
  );
}

function SidePanel({ node, records }: { node: GraphNode; records: QueryRecordSummary[] }) {
  const revise = useRevise();
  const branch = useBranch();
  const recordText = (id: string) => records.find((r) => r.id === id)?.query_text ?? "(query not in history)";
  const isHypothesis = HYPOTHESIS_TYPES.includes(node.node_type);
  return (
    <section aria-label="Node details" className="side-panel">
      <h3>{node.node_type.replace("_", " ")}</h3>
      {node.claim && <p><strong>Claim:</strong> {node.claim}</p>}
      {node.rationale && <p><strong>Rationale:</strong> {node.rationale}</p>}
      {node.confidence && <p><strong>Confidence:</strong> {node.confidence}</p>}
      <p><strong>Status:</strong> {nodeStatus(node)}</p>
      <h4>Evidence links</h4>
      {node.evidence_links.length === 0 ? (
        <p>No evidence linked.</p>
      ) : (
        <ul aria-label="Evidence links">
          {node.evidence_links.map((l) => (
            <li key={l.id}>
              <code>{short(recordText(l.execution_record_id))}</code> — {l.note}
            </li>
          ))}
        </ul>
      )}
      {isHypothesis && (
        <>
          <LinkEvidenceForm node={node} records={records} />
          <StatusForm node={node} />
          <h4>Revise this hypothesis</h4>
          <HypothesisForm
            key={`rev-${node.id}`}
            idPrefix={`rev-${node.id}`}
            submitLabel="Revise hypothesis"
            initial={{ claim: node.claim ?? "", rationale: node.rationale ?? "", confidence: (node.confidence as Confidence | null) ?? "" }}
            pending={revise.isPending}
            error={errText(revise.error)}
            onSubmit={(body) => revise.mutateAsync({ id: node.id, body })}
          />
          <h4>Start a new branch</h4>
          <p className="muted">A branch can start after a hypothesis has been falsified.</p>
          <HypothesisForm
            key={`br-${node.id}`}
            idPrefix={`br-${node.id}`}
            submitLabel="Start branch"
            pending={branch.isPending}
            error={errText(branch.error)}
            onSubmit={(body) => branch.mutateAsync({ id: node.id, body })}
          />
        </>
      )}
    </section>
  );
}

export default function ReasoningWorkspace({ ready, records }: { ready: boolean; records: QueryRecordSummary[] }) {
  const graph = useReasoningGraph(ready);
  const create = useCreateHypothesis();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const select = useCallback((id: string) => setSelectedId(id), []);
  const selected = graph.data?.nodes.find((n) => n.id === selectedId) ?? null;

  return (
    <div>
      <h3>Record a hypothesis</h3>
      <HypothesisForm
        idPrefix="new"
        submitLabel="Record hypothesis"
        pending={create.isPending}
        error={errText(create.error)}
        onSubmit={(body) => create.mutateAsync(body)}
      />

      <h3>Reasoning graph</h3>
      {graph.isError && <p role="alert" className="notice error">The graph could not be loaded. Reload the page to try again.</p>}
      {graph.data && graph.data.nodes.length === 0 && <p>No hypotheses recorded yet.</p>}
      {graph.data && graph.data.nodes.length > 0 && (
        <>
          <ReasoningGraphView graph={graph.data} selectedId={selectedId} onSelect={select} />
          <h4>Nodes (list view)</h4>
          <ul aria-label="Reasoning nodes" className="node-list">
            {graph.data.nodes.map((n) => (
              <li key={n.id}>
                <button
                  type="button"
                  aria-pressed={n.id === selectedId}
                  aria-label={`Select ${describeNode(n)}`}
                  onClick={() => select(n.id)}
                >
                  {n.node_type.replace("_", " ")}: {nodeLabel(n)}
                </button>{" "}
                <span className="muted">Status: {nodeStatus(n)} · {new Date(n.created_at).toLocaleTimeString()}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      {selected && <SidePanel key={selected.id} node={selected} records={records} />}
    </div>
  );
}
