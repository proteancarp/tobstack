import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";

let summary: any;

const notAttempted = {
  timeline: [], hypothesis_count: 0, falsified_count: 0, revised_count: 0,
  investigation: { level: "Unaided", level_label: "Unaided", hints: [] },
  transfer: { level: "Not_Attempted", level_label: "Not attempted", hints: [],
    outcome: "not_attempted", attempt_count: null },
  report_outcome: null,
};

beforeEach(() => {
  summary = notAttempted;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    let body: unknown = {};
    if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/summary") body = summary;
    else if (url === "/api/transfer/status") body = { question: "q", required_fields: [], unlocked: false, started: false, attempt_count: 0, locked_message: "x" };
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
      <MemoryRouter initialEntries={["/summary"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Summary page", () => {
  it("shows Not attempted for transfer, never Unaided, with no transfer hints or outcome", async () => {
    setup();
    const region = await screen.findByRole("region", { name: "Transfer" });
    expect(within(region).getByText("Not attempted")).toBeInTheDocument();
    expect(within(region).queryByText("Unaided")).toBeNull();
    expect(screen.queryByRole("list", { name: "Transfer hints" })).toBeNull();
    expect(screen.queryByText(/Transfer outcome/)).toBeNull();
    expect(screen.getByText(/completion summary of your investigation/i)).toBeInTheDocument();
    expect(screen.getByText("No hypotheses recorded yet.")).toBeInTheDocument();
  });

  it("renders timeline, counts, both levels, hint lists and transfer outcome", async () => {
    summary = {
      timeline: [
        { kind: "created", at: "2024-01-01T10:00:00Z", claim: "Refunds fan out" },
        { kind: "falsified", at: "2024-01-01T10:05:00Z", claim: "Refunds fan out" },
      ],
      hypothesis_count: 2, falsified_count: 1, revised_count: 1,
      investigation: { level: "Light", level_label: "Light",
        hints: [{ hint_id: "h1", tier: 2, stage: "brief", phase: "investigation" }] },
      transfer: { level: "Heavy", level_label: "Heavy",
        hints: [{ hint_id: "t1", tier: 3, stage: "transfer", phase: "transfer" }],
        outcome: "matched", attempt_count: 2 },
      report_outcome: "matched",
    };
    setup();
    const tl = await screen.findByRole("list", { name: "Reasoning timeline" });
    expect(within(tl).getAllByRole("listitem")).toHaveLength(2);
    expect(tl).toHaveTextContent("Marked Falsified");
    expect(screen.getByRole("list", { name: "Hypothesis counts" })).toHaveTextContent("Falsified: 1");
    expect(screen.getByRole("list", { name: "Investigation hints" })).toHaveTextContent("Tier 2");
    expect(screen.getByRole("list", { name: "Transfer hints" })).toHaveTextContent("Tier 3");
    expect(screen.getByText(/Transfer outcome/)).toHaveTextContent("Matched (2 attempts)");
    expect(screen.getByText(/Latest report/)).toHaveTextContent("Matched");
  });
});
