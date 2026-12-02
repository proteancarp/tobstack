import { screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import {
  consentAvailable, consentUnavailable, graphWithNode, makeRecord, makeReport,
  transferLocked,
} from "./handlers";
import { renderApp } from "./render";
import { server, useMsw } from "./server";

useMsw();

describe("stage components render from msw data", () => {
  it("brief and schema", async () => {
    renderApp("/brief");
    expect(await screen.findByText("$12,345.00")).toBeInTheDocument();
    expect(screen.getByText(/all amounts are usd cents/i)).toBeInTheDocument();
  });

  it("schema lists tables and columns", async () => {
    renderApp("/schema");
    expect(await screen.findByRole("heading", { name: "orders" })).toBeInTheDocument();
    expect(screen.getByText("order_id")).toBeInTheDocument();
  });

  it("hypothesise shows the graph nodes and the form", async () => {
    server.use(http.get("/api/reasoning-graph", () => HttpResponse.json(graphWithNode)));
    renderApp("/hypothesise");
    expect(await screen.findByRole("list", { name: "Reasoning nodes" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Claim" })).toBeInTheDocument();
  });

  it("investigate shows history entries", async () => {
    server.use(http.get("/api/queries", () => HttpResponse.json({ items: [makeRecord()] })));
    renderApp("/investigate");
    const list = await screen.findByRole("list", { name: "Query history" });
    expect(await within(list).findByText("SELECT 1")).toBeInTheDocument();
  });

  it("challenge shows the unavailable-AI notice and no consent buttons", async () => {
    renderApp("/challenge");
    expect(await screen.findByText(/AI-written challenges are not available/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
  });

  it("challenge shows the consent notice before the controls when AI is available", async () => {
    server.use(http.get("/api/consent", () => HttpResponse.json(consentAvailable)));
    renderApp("/challenge");
    const decline = await screen.findByRole("button", { name: "Decline" });
    const notice = screen.getByRole("note", { name: "What would be sent" });
    expect(notice.compareDocumentPosition(decline) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("report shows the form and a stored result", async () => {
    server.use(http.get("/api/report/latest", () => HttpResponse.json(makeReport())));
    renderApp("/report");
    expect(await screen.findByRole("form", { name: "Root cause report" })).toBeInTheDocument();
    expect(await screen.findByRole("region", { name: "Report result" })).toBeInTheDocument();
  });

  it("transfer locked shows the reason", async () => {
    renderApp("/transfer");
    expect(await screen.findByRole("region", { name: "Transfer locked" })).toHaveTextContent(
      transferLocked.locked_message!,
    );
  });

  it("summary shows counts", async () => {
    renderApp("/summary");
    expect(await screen.findByRole("list", { name: "Hypothesis counts" })).toBeInTheDocument();
  });
});

describe("query outcome rendering (Investigate, via msw)", () => {
  const cases: [string, Parameters<typeof makeRecord>[0], RegExp][] = [
    ["truncated", {
      truncated: true, total_row_count_known: false, total_row_count: null,
      truncation_message: "Showing first 500 rows. Total row count unknown.",
    }, /Showing first 500 rows\. Total row count unknown\./],
    ["success", { rows: [[1], [2]], row_count: 2 }, /2 row\(s\)\./],
    ["error", { outcome: "error", columns: null, rows: null, error_message: "column x does not exist" },
      /database reported an error: column x does not exist.*fix the query and run it again/i],
    ["timeout", { outcome: "timeout", columns: null, rows: null }, /timed out.*no partial rows.*run it again/i],
    ["rejected", { outcome: "rejected", columns: null, rows: null, rejection_category: "data_modification",
      error_message: "Only SELECT is allowed." }, /rejected before running.*data_modification.*rewrite it/i],
    ["rate_limited", { outcome: "rate_limited", columns: null, rows: null, retry_after_s: 12 },
      /too many queries.*not run.*try again in 12 second/i],
  ];
  it.each(cases)("%s", async (_name, over, text) => {
    server.use(http.post("/api/queries", () => HttpResponse.json(makeRecord(over))));
    const { user } = renderApp("/investigate");
    await user.click(await screen.findByRole("button", { name: "Run" }));
    const result = await screen.findByRole("region", { name: "Query result" });
    expect(result).toHaveTextContent(text);
    expect(await screen.findByRole("region", { name: "Audit feedback" })).toBeInTheDocument();
  });
});

describe('"Not attempted" is never shown as Unaided', () => {
  const noUnaidedTransfer = (el: HTMLElement) => {
    expect(el.textContent ?? "").not.toMatch(/Transfer assistance:\s*Unaided/);
    expect(el.textContent ?? "").toMatch(/Transfer assistance:\s*Not attempted/);
  };

  it("AssistanceIndicator in the header", async () => {
    renderApp("/brief");
    const group = await screen.findByRole("group", { name: "Assistance levels" });
    noUnaidedTransfer(group);
    expect(group).toHaveTextContent(/Investigation assistance:\s*Unaided/);
  });

  it("Report result", async () => {
    server.use(http.get("/api/report/latest", () => HttpResponse.json(makeReport())));
    renderApp("/report");
    noUnaidedTransfer(await screen.findByRole("region", { name: "Report result" }));
  });

  it("Summary", async () => {
    renderApp("/summary");
    const region = await screen.findByRole("region", { name: "Transfer" });
    expect(region).toHaveTextContent("Not attempted");
    expect(region).not.toHaveTextContent("Unaided");
  });

  it("Transfer page (locked and unlocked but not started)", async () => {
    server.use(http.get("/api/transfer/status", () =>
      HttpResponse.json({ ...transferLocked, unlocked: true, locked_message: null })));
    renderApp("/transfer");
    expect(await screen.findByRole("button", { name: "Start the transfer challenge" })).toBeInTheDocument();
    noUnaidedTransfer(await screen.findByRole("group", { name: "Assistance levels" }));
    expect(screen.queryByRole("region", { name: "Hints" })).toBeNull();
  });

  it("consent state helper keeps unavailable payload shape", () => {
    expect(consentUnavailable.ai_available).toBe(false);
  });
});
