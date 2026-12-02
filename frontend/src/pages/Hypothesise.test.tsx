import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import App from "../App";
import type { GraphNode, GraphOut } from "../api/types";

const emptyRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: function* () {} }) as unknown as DOMRectList;
Range.prototype.getClientRects = emptyRects;
Range.prototype.getBoundingClientRect = () => new DOMRect();

const audit = { outcome: "No_Findings", findings: [], inconclusive_rules: [], unsupported_reason: null, notice: null };
const record = {
  id: "q1", context: "investigation", query_text: "SELECT count(*) FROM case_data.refunds",
  submitted_at: "2024-01-01T10:00:00Z", outcome: "success", duration_ms: 1, row_count: 1, truncated: false,
  total_row_count: 1, total_row_count_known: true, error_message: null, retry_after_s: null, audit,
  columns: ["n"], rows: [[1]], truncation_message: null, rejection_category: null,
};

function hyp(over: Partial<GraphNode> = {}): GraphNode {
  return {
    id: "h1", node_type: "hypothesis", claim: "Refunds double count", rationale: "Joins multiply rows",
    confidence: "Medium", status: "Open", current_status: "Open", created_at: "2024-01-01T10:00:00Z",
    evidence_links: [], ...over,
  };
}

let graph: GraphOut;
let calls: { url: string; body: any }[];
let failWith: Record<string, string>;

beforeEach(() => {
  graph = { nodes: [], edges: [] };
  calls = [];
  failWith = {};
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = {};
    if (init?.method === "POST") {
      const parsed = init.body ? JSON.parse(init.body as string) : {};
      calls.push({ url, body: parsed });
      if (failWith[url]) return new Response(JSON.stringify({ detail: failWith[url] }), { status: 422 });
    }
    if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/reasoning-graph") body = graph;
    else if (url === "/api/queries" && init?.method === "POST") body = record;
    else if (url === "/api/queries") body = { items: [record] };
    else if (url === "/api/hypotheses") body = hyp();
    else if (url.endsWith("/evidence")) body = { links: [] };
    else if (url.startsWith("/api/hypotheses/")) body = hyp();
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function setup(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

const post = (suffix: string) => calls.find((c) => c.url.endsWith(suffix));

test("creating a hypothesis requires claim, rationale and confidence", async () => {
  setup("/hypothesise");
  await userEvent.click(await screen.findByRole("button", { name: "Record hypothesis" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/claim.*rationale.*confidence/i);
  expect(calls).toHaveLength(1); // only bootstrap
  await userEvent.type(screen.getByLabelText("Claim"), "Refunds fan out");
  await userEvent.type(screen.getByLabelText("Rationale"), "Join to items");
  await userEvent.selectOptions(screen.getByLabelText("Confidence"), "High");
  await userEvent.click(screen.getByRole("button", { name: "Record hypothesis" }));
  await waitFor(() => expect(post("/api/hypotheses")?.body).toEqual({
    claim: "Refunds fan out", rationale: "Join to items", confidence: "High",
  }));
});

test("list view shows nodes with statuses; keyboard selection opens the evidence panel", async () => {
  graph = {
    nodes: [hyp({
      current_status: "Supported",
      evidence_links: [{ id: "l1", reasoning_node_id: "h1", execution_record_id: "q1", note: "Count looks high", created_at: "2024-01-01T10:00:00Z" }],
    })],
    edges: [],
  };
  setup("/hypothesise");
  const list = await screen.findByRole("list", { name: "Reasoning nodes" });
  expect(within(list).getByText(/Status: Supported/)).toBeInTheDocument();
  const btn = within(list).getByRole("button", { name: /Refunds double count/ });
  await userEvent.tab(); // move into the page; then focus the button directly and use the keyboard
  btn.focus();
  await userEvent.keyboard("{Enter}");
  const panel = await screen.findByRole("region", { name: "Node details" });
  const links = within(panel).getByRole("list", { name: "Evidence links" });
  expect(links).toHaveTextContent(/Count looks high/);
  expect(links).toHaveTextContent(/SELECT count/);
});

test("canvas nodes are focusable buttons that open the panel with Space", async () => {
  graph = { nodes: [hyp()], edges: [] };
  setup("/hypothesise");
  const canvas = await screen.findByRole("group", { name: "Reasoning graph canvas" });
  const node = await within(canvas).findByRole("button", { name: /^hypothesis Refunds double count/ });
  node.focus();
  await userEvent.keyboard(" ");
  expect(await screen.findByRole("region", { name: "Node details" })).toBeInTheDocument();
});

async function openPanel() {
  graph = { nodes: [hyp()], edges: [] };
  setup("/hypothesise");
  await userEvent.click(await screen.findByRole("button", { name: /Select hypothesis: Refunds/ }));
  return screen.findByRole("region", { name: "Node details" });
}

test("linking evidence posts the chosen queries and note", async () => {
  const panel = await openPanel();
  const form = within(panel).getByRole("form", { name: "Link evidence" });
  await userEvent.click(await within(form).findByRole("checkbox", { name: /SELECT count/ }));
  await userEvent.type(within(form).getByLabelText("Note"), "Shows refund total");
  await userEvent.click(within(form).getByRole("button", { name: "Link evidence" }));
  await waitFor(() => expect(post("/h1/evidence")?.body).toEqual({
    execution_record_ids: ["q1"], note: "Shows refund total",
  }));
});

test("status change shows the 422 message as text", async () => {
  failWith["/api/hypotheses/h1/status"] = "Link at least one execution record as evidence first.";
  const panel = await openPanel();
  const form = within(panel).getByRole("form", { name: "Change status" });
  await userEvent.click(within(form).getByRole("button", { name: "Change status" }));
  expect(await within(form).findByRole("alert")).toHaveTextContent("Link at least one execution record as evidence first.");
  expect(post("/h1/status")?.body).toMatchObject({ status: "Supported", evidence_link_ids: [] });
});

test("revise and branch call their endpoints", async () => {
  const panel = await openPanel();
  await userEvent.selectOptions(within(panel).getByLabelText("Confidence", { selector: "#rev-h1-confidence" }), "Low");
  await userEvent.click(within(panel).getByRole("button", { name: "Revise hypothesis" }));
  await waitFor(() => expect(post("/h1/revise")?.body).toEqual({
    claim: "Refunds double count", rationale: "Joins multiply rows", confidence: "Low",
  }));

  await userEvent.type(within(panel).getByLabelText("Claim", { selector: "#br-h1-claim" }), "Discounts");
  await userEvent.type(within(panel).getByLabelText("Rationale", { selector: "#br-h1-rationale" }), "NULLs");
  await userEvent.selectOptions(within(panel).getByLabelText("Confidence", { selector: "#br-h1-confidence" }), "Low");
  await userEvent.click(within(panel).getByRole("button", { name: "Start branch" }));
  await waitFor(() => expect(post("/h1/branch")?.body).toEqual({ claim: "Discounts", rationale: "NULLs", confidence: "Low" }));
});

test("first-query prompt appears when no hypothesis exists and can be dismissed", async () => {
  setup("/investigate");
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  const prompt = await screen.findByRole("region", { name: "Hypothesis prompt" });
  expect(within(prompt).getByRole("link", { name: "Record a hypothesis" })).toBeInTheDocument();
  await userEvent.click(within(prompt).getByRole("button", { name: "Dismiss and continue" }));
  expect(screen.queryByRole("region", { name: "Hypothesis prompt" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Run" })).toBeEnabled();
});

test("no prompt when a hypothesis already exists", async () => {
  graph = { nodes: [hyp()], edges: [] };
  setup("/investigate");
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  await screen.findByRole("list", { name: "Query history" });
  await waitFor(() => expect(calls.some((c) => c.url === "/api/queries")).toBe(true));
  expect(screen.queryByRole("region", { name: "Hypothesis prompt" })).not.toBeInTheDocument();
});
