import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import App from "../App";
import type { GraphNode, ReportOut } from "../api/types";
import { dollars } from "./ReportPage";

const D = ["non_eligible_order_status", "non_eligible_refund_status", "null_discount",
  "refund_free_orders", "single_item_multi_refund"];
const candidates = {
  causes: [{ id: "root", label: "Join before aggregate" }, ...D.map((d) => ({ id: d, label: `Label ${d}` }))],
  distractor_ids: D,
};
const node: GraphNode = {
  id: "h1", node_type: "hypothesis", claim: "c", rationale: "r", confidence: "Low", status: "Open",
  current_status: "Open", created_at: "2024-01-01T10:00:00Z", evidence_links: [],
};
const rec = (id: string) => ({
  id, context: "investigation", query_text: `SELECT ${id}`, submitted_at: "2024-01-01T10:00:00Z",
  outcome: "success", duration_ms: 1, row_count: 1, truncated: false, total_row_count: 1,
  total_row_count_known: true, error_message: null, retry_after_s: null,
  audit: { outcome: "No_Findings", findings: [], inconclusive_rules: [], unsupported_reason: null, notice: null },
});
const base: ReportOut = {
  id: "r1", submitted_at: "2024-01-01T10:00:00Z", outcome: "matched", message: "Your corrected figure and cause both match.",
  selected_cause: "root", selected_cause_label: "x", explanation: "e", corrected_figure_minor_units: 100,
  figure_matches: true, cause_matches: true, missing_items: [], hypotheses: [], evidence: [],
  assistance: { investigation_level: "Light", investigation_hints: [{ hint_id: "a", stage: "brief", tier: 1 }],
    transfer_level: "Not_Attempted", transfer_hints: [] },
  revealed: { reconciliation_minor_units: 123456, discrepancy_minor_units: 789 },
};

let nodes: GraphNode[];
let response: ReportOut;
let latest: ReportOut | null;
let posts: any[];

beforeEach(() => {
  nodes = [node];
  posts = [];
  latest = null;
  response = base;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = {};
    if (init?.method === "POST") {
      if (url === "/api/report") {
        posts.push(JSON.parse(init.body as string));
        latest = response;
        body = response;
      }
    } else if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/report/candidates") body = candidates;
    else if (url === "/api/report/latest") {
      return latest ? new Response(JSON.stringify(latest), { status: 200 })
        : new Response(JSON.stringify({ detail: "Not found." }), { status: 404 });
    }
    else if (url === "/api/reasoning-graph") body = { nodes, edges: [] };
    else if (url === "/api/queries") body = { items: [rec("q1"), rec("q2")] };
    else if (url === "/api/assistance-levels")
      body = { investigation: { level: "Unaided", hints: [] }, transfer: { level: "Not_Attempted", hints: [] } };
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/report"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test("dollars formats cents", () => {
  expect(dollars(123456)).toBe("$1,234.56");
  expect(dollars(5)).toBe("$0.05");
});

test("links to Hypothesise when none recorded and lists one evidence row per distractor", async () => {
  nodes = [];
  setup();
  expect(await screen.findByRole("status")).toHaveTextContent("not recorded a hypothesis");
  for (const d of D) expect(await screen.findByRole("group", { name: `Evidence against: Label ${d}` })).toBeInTheDocument();
});

test("figure input accepts only digits and previews dollars", async () => {
  setup();
  const input = await screen.findByLabelText(/Corrected net sales figure/);
  await userEvent.type(input, "12a.3-4");
  expect(input).toHaveValue("1234");
  expect(screen.getByText("= $12.34")).toBeInTheDocument();
});

test("submits the structured body and reveals figures on a match", async () => {
  setup();
  await screen.findByRole("option", { name: "Join before aggregate" });
  await userEvent.selectOptions(screen.getByLabelText("Selected cause"), "root");
  await userEvent.type(screen.getByLabelText("Explanation"), "because");
  await userEvent.click(await screen.findByRole("checkbox", { name: /SELECT q1/ }));
  await userEvent.type(screen.getByLabelText(/Corrected net sales figure/), "123456");
  const g = await screen.findByRole("group", { name: "Evidence against: Label null_discount" });
  await userEvent.selectOptions(within(g).getByLabelText("Query for this cause"), "q2");
  await userEvent.type(within(g).getByLabelText("Interpretation note for this cause"), "no effect");
  await userEvent.click(screen.getByRole("button", { name: "Submit report" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0].selected_cause).toBe("root");
  expect(posts[0].supporting_execution_ids).toEqual(["q1"]);
  expect(posts[0].corrected_figure_minor_units).toBe(123456);
  expect(posts[0].distractor_evidence.null_discount).toEqual({ execution_id: "q2", note: "no effect" });
  expect(posts[0].distractor_evidence.refund_free_orders).toEqual({ execution_id: null, note: null });
  const reveal = await screen.findByRole("region", { name: "Reconciliation reveal" });
  expect(reveal).toHaveTextContent("$1,234.56");
  expect(reveal).toHaveTextContent("$7.89");
  expect(screen.getByRole("region", { name: "Report result" })).toHaveTextContent("Transfer assistance: Not attempted");
  expect(screen.getByRole("link", { name: /Download report/ })).toHaveAttribute("href", "/api/report/latest/export");
  expect(screen.getByRole("list", { name: "Investigation hints used" })).toHaveTextContent("Tier 1");
});

test("incomplete report names missing items", async () => {
  response = { ...base, outcome: "rejected_incomplete", message: "Your report is incomplete.", revealed: null,
    figure_matches: null, cause_matches: null,
    missing_items: [{ code: "hypothesis", label: "A recorded hypothesis" }, { code: "distractor:null_discount", label: "Evidence for NULL discount" }] };
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Submit report" }));
  const list = await screen.findByRole("list", { name: "Missing items" });
  expect(list).toHaveTextContent("A recorded hypothesis");
  expect(list).toHaveTextContent("Evidence for NULL discount");
  expect(screen.queryByRole("region", { name: "Reconciliation reveal" })).not.toBeInTheDocument();
});

test("figure and cause mismatches are reported separately without values", async () => {
  response = { ...base, outcome: "figure_mismatch", figure_matches: false, cause_matches: true, revealed: null };
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Submit report" }));
  const cmp = await screen.findByRole("list", { name: "Comparison" });
  expect(cmp).toHaveTextContent("Corrected figure: does not match");
  expect(cmp).toHaveTextContent("Selected cause: matches");
  expect(screen.queryByRole("region", { name: "Reconciliation reveal" })).not.toBeInTheDocument();
  expect(document.body).not.toHaveTextContent("123456");
});

test("shows the latest stored report on load and the report hint panel", async () => {
  latest = { ...base, outcome: "cause_mismatch", figure_matches: true, cause_matches: false, revealed: null };
  setup();
  expect(await screen.findByRole("list", { name: "Comparison" })).toHaveTextContent("Selected cause: does not match");
  expect(screen.getByRole("button", { name: /hint/i })).toBeInTheDocument();
});
