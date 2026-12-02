import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import App from "./App";
import type { BriefResponse, SchemaResponse } from "./api/types";

const brief: BriefResponse = {
  title: "Vanishing Ledger Cents",
  summary: "Finance says the dashboard is wrong.",
  dashboard_figure_minor_units: 1234500,
  dashboard_figure_display: "$12,345.00",
  finance_dispute: "Finance disputes the dashboard net sales figure.",
  business_rules: ["Only Completed orders count."],
  currency_note: "All amounts are USD cents.",
};
const schema: SchemaResponse = {
  tables: [
    {
      name: "order_items",
      description: "Line items.",
      columns: [
        { name: "discount_minor_units", data_type: "bigint", nullable: true, is_primary_key: false, references: null, description: "Discount in cents." },
        { name: "order_id", data_type: "bigint", nullable: false, is_primary_key: false, references: "orders.order_id", description: "Parent order." },
      ],
    },
  ],
};

const calls: { url: string; init?: RequestInit }[] = [];

function mockFetch(newSession = false) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      const body =
        url === "/api/session/bootstrap"
          ? { new_session: newSession, notice: newSession ? "Earlier work is unavailable." : null }
          : url === "/api/case/brief"
            ? brief
            : schema;
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  calls.length = 0;
  vi.unstubAllGlobals();
});

test("brief shows the figure and dispute, and no reconciliation figures", async () => {
  mockFetch();
  renderAt("/brief");
  expect(await screen.findByText("$12,345.00")).toBeInTheDocument();
  expect(screen.getByText(/finance disputes the dashboard/i)).toBeInTheDocument();
  expect(screen.getByText(/all amounts are usd cents/i)).toBeInTheDocument();
  expect(screen.queryByText(/reconciliation|discrepancy/i)).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /privacy notice/i })).toBeInTheDocument();
  expect(screen.getByText(/30 days of inactivity/i)).toBeInTheDocument();
});

test("schema shows tables and nullability", async () => {
  mockFetch();
  renderAt("/schema");
  expect(await screen.findByRole("heading", { name: "order_items" })).toBeInTheDocument();
  expect(screen.getByText(/yes \(may be null\)/i)).toBeInTheDocument();
  expect(screen.getByText("References orders.order_id")).toBeInTheDocument();
});

test("bootstrap mutation sends JSON and CSRF headers; new-session notice is shown", async () => {
  mockFetch(true);
  renderAt("/brief");
  expect(await screen.findByText("Earlier work is unavailable.")).toBeInTheDocument();
  const boot = calls.find((c) => c.url === "/api/session/bootstrap")!;
  expect(boot.init?.method).toBe("POST");
  const headers = boot.init?.headers as Record<string, string>;
  expect(headers["Content-Type"]).toBe("application/json");
  expect(headers["X-Tobstack-CSRF"]).toBe("1");
});
