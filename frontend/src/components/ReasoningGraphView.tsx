import { Background, Handle, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useMemo } from "react";
import type { GraphOut, GraphNode } from "../api/types";

export const HYPOTHESIS_TYPES = ["hypothesis", "revision", "branch"];

export function nodeStatus(n: GraphNode): string {
  return n.current_status ?? n.status ?? "Open";
}

export function nodeLabel(n: GraphNode): string {
  const text = n.claim ?? n.rationale ?? "(no text)";
  return text.length > 60 ? `${text.slice(0, 60)}…` : text;
}

export function describeNode(n: GraphNode): string {
  return `${n.node_type.replace("_", " ")}: ${nodeLabel(n)}. Status ${nodeStatus(n)}.`;
}

interface NodeData extends Record<string, unknown> {
  graphNode: GraphNode;
  selected: boolean;
  onSelect: (id: string) => void;
}

function LabNode({ data }: NodeProps<Node<NodeData>>) {
  const { graphNode, selected, onSelect } = data;
  return (
    <div className={`rf-node${selected ? " selected" : ""}`}>
      <Handle type="target" position={Position.Top} isConnectable={false} />
      <button
        type="button"
        className="rf-node-button"
        aria-pressed={selected}
        onClick={() => onSelect(graphNode.id)}
      >
        {/* No aria-label: the accessible name is the visible text (WCAG 2.5.3). */}
        <strong>{graphNode.node_type.replace("_", " ")}</strong>{" "}
        <span>{nodeLabel(graphNode)}</span>{" "}
        <span className="muted">{nodeStatus(graphNode)}</span>
      </button>
      <Handle type="source" position={Position.Bottom} isConnectable={false} />
    </div>
  );
}

const nodeTypes = { lab: LabNode };
const W = 220;
const H = 90;

function layout(graph: GraphOut) {
  const depth = new Map<string, number>(graph.nodes.map((n) => [n.id, 0]));
  for (let i = 0; i < graph.nodes.length; i++) {
    for (const e of graph.edges) {
      const d = (depth.get(e.from_node_id) ?? 0) + 1;
      if (d > (depth.get(e.to_node_id) ?? 0) && d < graph.nodes.length) depth.set(e.to_node_id, d);
    }
  }
  const perDepth = new Map<number, number>();
  return graph.nodes.map((n) => {
    const d = depth.get(n.id) ?? 0;
    const col = perDepth.get(d) ?? 0;
    perDepth.set(d, col + 1);
    return { n, x: col * (W + 40), y: d * (H + 50) };
  });
}

interface Props {
  graph: GraphOut;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

export default function ReasoningGraphView({ graph, selectedId, onSelect }: Props) {
  const nodes: Node<NodeData>[] = useMemo(
    () =>
      layout(graph).map(({ n, x, y }) => ({
        id: n.id,
        type: "lab",
        position: { x, y },
        width: W,
        height: H,
        data: { graphNode: n, selected: n.id === selectedId, onSelect },
      })),
    [graph, selectedId, onSelect],
  );
  const edges: Edge[] = useMemo(
    () =>
      graph.edges.map((e) => ({
        id: e.id,
        source: e.from_node_id,
        target: e.to_node_id,
        label: e.relationship.replace("_", " "),
      })),
    [graph.edges],
  );
  return (
    <div className="rf-wrap" role="group" aria-label="Reasoning graph canvas">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        fitView
        proOptions={{ hideAttribution: true }}
      >
        <Background />
      </ReactFlow>
    </div>
  );
}
