import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EditorView } from "@codemirror/view";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import App from "../App";
import type { AuditOut, QueryRecordDetail } from "../api/types";

const noFindings: AuditOut = {
  outcome: "No_Findings", findings: [], inconclusive_rules: [], unsupported_reason: null,
  notice: "No findings does not prove the query is correct.",
};

function rec(over: Partial<QueryRecordDetail>): QueryRecordDetail {
  return {
    id: "r1", context: "investigation", query_text: "SELECT 1", submitted_at: "2024-01-01T10:00:00Z",
    outcome: "success", duration_ms: 5, row_count: 1, truncated: false, total_row_count: 1,
    total_row_count_known: true, error_message: null, retry_after_s: null, audit: noFindings,
    columns: ["n"], rows: [[1]], truncation_message: null, rejection_category: null, ...over,
  };
}

// jsdom lacks layout APIs that CodeMirror measures.
const emptyRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: function* () {} }) as unknown as DOMRectList;
Range.prototype.getClientRects = emptyRects;
Range.prototype.getBoundingClientRect = () => new DOMRect();

let history: QueryRecordDetail[];
let next: QueryRecordDetail;
const posts: string[] = [];

beforeEach(() => {
  history = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      let body: unknown = {};
      if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
      else if (url === "/api/reasoning-graph") body = { nodes: [{ id: "h", node_type: "hypothesis", claim: "c", rationale: "r", confidence: "Low", status: "Open", current_status: "Open", created_at: "2024-01-01T10:00:00Z", evidence_links: [] }], edges: [] };
      else if (url === "/api/queries" && init?.method === "POST") {
        posts.push(JSON.parse(init.body as string).sql_text);
        history.push(next);
        body = next;
      } else if (url === "/api/queries") body = { items: history };
      else if (url.startsWith("/api/queries/")) body = history.find((h) => url.endsWith(h.id));
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
});
afterEach(() => {
  posts.length = 0;
  vi.unstubAllGlobals();
});

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/investigate"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

async function type(text: string) {
  const content = await screen.findByRole("textbox", { name: "SQL query" });
  const view = EditorView.findFromDOM(content.closest(".cm-editor") as HTMLElement)!;
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
  return content;
}

test("Run button submits the editor text and shows rows and the No_Findings notice", async () => {
  next = rec({ rows: [[42]], columns: ["answer"] });
  setup();
  await type("SELECT 42 AS answer");
  await userEvent.click(screen.getByRole("button", { name: "Run" }));
  expect(await screen.findByRole("cell", { name: "42" })).toBeInTheDocument();
  expect(posts).toEqual(["SELECT 42 AS answer"]);
  expect(screen.getByText(/does not prove the query is correct/i)).toBeInTheDocument();
});

test("Ctrl+Enter submits", async () => {
  next = rec({});
  setup();
  const content = await type("SELECT 7");
  content.focus();
  await userEvent.keyboard("{Control>}{Enter}{/Control}");
  await waitFor(() => expect(posts).toEqual(["SELECT 7"]));
});

test("truncated result shows the total-unknown message", async () => {
  next = rec({ truncated: true, total_row_count_known: false, total_row_count: null,
    truncation_message: "Showing first 500 rows. Total row count unknown." });
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  expect(await screen.findByText("Showing first 500 rows. Total row count unknown.")).toBeInTheDocument();
});

test.each([
  ["timeout", { outcome: "timeout", columns: null, rows: null }, /timed out.*no partial rows/i],
  ["rejected", { outcome: "rejected", columns: null, rows: null, rejection_category: "data_modification", error_message: "Only SELECT is allowed." }, /rejected.*data_modification.*only select is allowed/i],
  ["error", { outcome: "error", columns: null, rows: null, error_message: "column x does not exist" }, /column x does not exist.*run it again/i],
  ["rate_limited", { outcome: "rate_limited", columns: null, rows: null, retry_after_s: 12 }, /try again in 12 second/i],
] as const)("%s outcome renders explanatory text", async (_n, over, pattern) => {
  next = rec(over as Partial<QueryRecordDetail>);
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(pattern);
});

test("audit findings and unsupported reason render", async () => {
  next = rec({
    audit: { outcome: "Findings", findings: [{ rule_id: "R1", matched_part: "SUM(r.amount)", reason: "Refunds fan out." }],
      inconclusive_rules: ["R2"], unsupported_reason: null, notice: null },
  });
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Run" }));
  const audit = await screen.findByRole("region", { name: "Audit feedback" });
  expect(within(audit).getByText(/Refunds fan out/)).toBeInTheDocument();
  expect(within(audit).getByText(/Inconclusive rules.*R2/)).toBeInTheDocument();
});

test("history lists attempts; View shows detail; Rerun submits the same text again", async () => {
  history = [rec({ id: "a", query_text: "SELECT 1" }), rec({ id: "b", query_text: "SELECT 2", outcome: "error", columns: null, rows: null, error_message: "boom" })];
  next = rec({ id: "c", query_text: "SELECT 2" });
  setup();
  const list = await screen.findByRole("list", { name: "Query history" });
  await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(2));
  await userEvent.click(screen.getByRole("button", { name: "View record b" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/boom/);
  await userEvent.click(screen.getByRole("button", { name: "Rerun query b" }));
  await waitFor(() => expect(posts).toEqual(["SELECT 2"]));
  await waitFor(() => expect(within(screen.getByRole("list", { name: "Query history" })).getAllByRole("listitem")).toHaveLength(3));
});
