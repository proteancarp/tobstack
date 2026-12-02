import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

const QUESTION = "Calculate net revenue for each customer segment: the gross sales from eligible orders minus completed refunds associated with those orders, attributed to the customer's segment.";
let unlocked: boolean;
let started: boolean;
let answer: any;
let transferLevel: string;

const exec = {
  id: "e1", context: "transfer", query_text: "SELECT 1", submitted_at: "2024-01-01T10:00:00Z",
  outcome: "success", duration_ms: 1, row_count: 1, truncated: false, total_row_count: 1,
  total_row_count_known: true, error_message: null, retry_after_s: null,
  columns: ["a", "b"], rows: [["Consumer", 1]], truncation_message: null,
  audit: { outcome: "Findings", findings: [{ rule_id: "R1", matched_part: "JOIN", reason: "fan-out" }],
    inconclusive_rules: [], unsupported_reason: null, notice: null },
};

beforeEach(() => {
  unlocked = false; started = false; transferLevel = "Not_Attempted";
  answer = { outcome: "value_mismatch", message: "Some values differ.", structural_issues: [],
    differing_segments: ["Business"], attempt_count: 1, execution: exec };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = {};
    if (init?.method === "POST") {
      if (url === "/api/transfer/start") { started = true; transferLevel = "Unaided"; body = { started: true, newly_started: true, started_at: "x" }; }
      if (url === "/api/transfer/answer") body = answer;
    } else if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/transfer/status")
      body = { question: QUESTION, required_fields: ["Customer_Segment", "Net_Revenue_Minor_Units"],
        unlocked, started, attempt_count: 0, locked_message: unlocked ? null : "The transfer challenge is locked." };
    else if (url === "/api/transfer/attempts") body = { attempt_count: 0, items: [] };
    else if (url === "/api/assistance-levels")
      body = { investigation: { level: "Unaided", hints: [] }, transfer: { level: transferLevel, hints: [] } };
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/transfer"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Transfer page", () => {
  it("shows the locked state, the question and required columns", async () => {
    setup();
    expect(await screen.findByText(QUESTION)).toBeInTheDocument();
    expect(screen.getByText("Net_Revenue_Minor_Units")).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Transfer locked" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /start the transfer/i })).toBeNull();
    expect(screen.getByText(/locked until your report matches/i)).toBeInTheDocument();
  });

  it("confirms start, updates the transfer assistance level and submits an answer", async () => {
    unlocked = true;
    const user = userEvent.setup();
    setup();
    expect(await screen.findByText(/Transfer assistance:/)).toHaveTextContent("Not attempted");
    await user.click(await screen.findByRole("button", { name: /start the transfer challenge/i }));
    expect(screen.getByText(/begins its separate assistance record/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /confirm and start/i }));
    await user.click(await screen.findByRole("button", { name: /submit answer/i }));
    expect(await screen.findByText(/Segments that differ/)).toHaveTextContent("Business");
    expect(screen.getByText(/The correct values are not shown/)).toBeInTheDocument();
    expect(screen.getByText(/fan-out/)).toBeInTheDocument();
    expect(screen.getByLabelText("Attempt count")).toHaveTextContent("1");
    await waitFor(() => expect(screen.getByText(/Transfer assistance:/)).toHaveTextContent("Unaided"));
  });

  it("lists structural issues", async () => {
    unlocked = true; started = true; transferLevel = "Unaided";
    answer = { ...answer, outcome: "structural_mismatch", message: "Bad shape.",
      structural_issues: ["The segment Business is missing."], differing_segments: [] };
    const user = userEvent.setup();
    setup();
    await user.click(await screen.findByRole("button", { name: /submit answer/i }));
    expect(await screen.findByRole("list", { name: "Structural issues" })).toHaveTextContent("Business is missing");
  });
});
