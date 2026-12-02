import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import App from "../App";
import type { AssistanceLevelsOut, HintOut } from "../api/types";

const brief = {
  title: "Vanishing Ledger Cents", summary: "s", dashboard_figure_minor_units: 100,
  dashboard_figure_display: "$1.00", finance_dispute: "d", business_rules: ["r"], currency_note: "c",
};
const mk = (tier: number, stage = "brief"): HintOut => ({
  hint_id: `h${tier}`, tier, text: `Hint text ${tier}`, phase: "investigation", stage,
});

let levels: AssistanceLevelsOut;
let posts: { url: string; body: any }[];
let hintStatus: number;

beforeEach(() => {
  levels = { investigation: { level: "Unaided", hints: [] }, transfer: { level: "Not_Attempted", hints: [] } };
  posts = [];
  hintStatus = 200;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = {};
    if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/case/brief") body = brief;
    else if (url === "/api/assistance-levels") body = levels;
    else if (url === "/api/hints" && init?.method === "POST") {
      const b = JSON.parse(init.body as string);
      posts.push({ url, body: b });
      if (hintStatus === 409) {
        return new Response(JSON.stringify({ detail: "Transfer hints are locked." }), { status: 409 });
      }
      const next = [1, 2, 3].find((t) => !levels.investigation.hints.some((h) => h.tier === t));
      if (!next) body = { hint: null, no_more_hints: true, message: "There are no more hints for this stage." };
      else {
        const tier = b.requested_tier && b.requested_tier > next ? b.requested_tier : next;
        const hint = mk(tier);
        levels = { ...levels, investigation: { level: "Light", hints: [...levels.investigation.hints, hint] } };
        body = { hint, no_more_hints: false, message: null };
      }
    }
    return new Response(JSON.stringify(body), { status: 200 });
  }));
});
afterEach(() => vi.unstubAllGlobals());

function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test("indicator shows Not attempted for the Transfer level, never Unaided", async () => {
  setup();
  const ind = await screen.findByLabelText("Assistance levels");
  expect(ind).toHaveTextContent("Investigation assistance: Unaided");
  expect(ind).toHaveTextContent("Transfer assistance: Not attempted");
  expect(ind).not.toHaveTextContent(/Transfer assistance: Unaided/);
});

test("requesting a hint posts the stage and lists the revealed hint", async () => {
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Request a hint" }));
  await waitFor(() => expect(posts[0].body).toEqual({ phase: "investigation", stage: "brief" }));
  const list = await screen.findByRole("list", { name: "Revealed hints" });
  expect(within(list).getByText(/Hint text 1/)).toBeInTheDocument();
  expect(await screen.findByLabelText("Assistance levels")).toHaveTextContent("Investigation assistance: Light");
});

test("requesting a higher tier warns and sends requested_tier", async () => {
  setup();
  await userEvent.selectOptions(await screen.findByLabelText("Request a specific tier"), "3");
  expect(screen.getByRole("note")).toHaveTextContent(/heavier assistance/);
  await userEvent.click(screen.getByRole("button", { name: "Request tier 3" }));
  await waitFor(() => expect(posts[0].body).toEqual({ phase: "investigation", stage: "brief", requested_tier: 3 }));
  expect(await screen.findByText(/Hint text 3/)).toBeInTheDocument();
});

test("no more hints message is shown when all tiers are revealed", async () => {
  levels.investigation.hints = [mk(1), mk(2), mk(3)];
  setup();
  const list = await screen.findByRole("list", { name: "Revealed hints" });
  expect(within(list).getAllByRole("listitem")).toHaveLength(3);
  expect(screen.getByRole("button", { name: "Request a hint" })).toBeDisabled();
});

test("a 409 error message is shown as text", async () => {
  hintStatus = 409;
  setup();
  await userEvent.click(await screen.findByRole("button", { name: "Request a hint" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Transfer hints are locked.");
});
