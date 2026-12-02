import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import App from "../App";
import type { ChallengeOut, ConsentOut, GraphNode } from "../api/types";

const notice = {
  what_is_sent: ["The hypothesis you pick."], not_sent: ["Your session identifier."],
  recipient: "an external AI provider (not yet selected)", purpose: "To challenge you.",
  statement: "Nothing is sent before you consent.",
};
const node: GraphNode = {
  id: "h1", node_type: "hypothesis", claim: "Refunds double count", rationale: "r", confidence: "Medium",
  status: "Open", current_status: "Open", created_at: "2024-01-01T10:00:00Z", evidence_links: [],
};
const scripted: ChallengeOut = {
  id: "c1", node_id: "h1", kind: "evidence_interpretation", question: "What else could explain this?",
  source: "scripted", label: "Scripted", evidence_refs: [{ type: "hypothesis", id: "h1", label: "Your hypothesis" }],
  note: "AI unavailable or not consented — scripted challenge", created_at: "2024-01-01T10:00:00Z",
};

let consent: ConsentOut;
let challenges: ChallengeOut[];
let nodes: GraphNode[];
let posts: { url: string; body: any }[];
let challengeStatus: number;

beforeEach(() => {
  consent = { state: "not_given", ai_available: false, notice };
  challenges = [];
  nodes = [node];
  posts = [];
  challengeStatus = 200;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = {};
    if (init?.method === "POST") {
      const b = init.body ? JSON.parse(init.body as string) : {};
      posts.push({ url, body: b });
      if (url === "/api/consent") {
        const state = ({ grant: "granted", decline: "declined", withdraw: "withdrawn" } as const)[b.decision as "grant"];
        consent = { ...consent, state };
        body = consent;
      } else if (url === "/api/challenges") {
        if (challengeStatus === 404) return new Response(JSON.stringify({ detail: "Not found." }), { status: 404 });
        challenges = [...challenges, scripted];
        body = scripted;
      }
    } else if (url === "/api/session/bootstrap") body = { new_session: false, notice: null };
    else if (url === "/api/consent") body = consent;
    else if (url === "/api/challenges") body = { items: challenges };
    else if (url === "/api/reasoning-graph") body = { nodes, edges: [] };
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
      <MemoryRouter initialEntries={["/challenge"]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

test("when AI is unavailable, explains scripted challenges and shows no consent buttons", async () => {
  setup();
  const panel = await screen.findByRole("region", { name: "AI consent" }, { timeout: 5000 });
  expect(panel).toHaveTextContent(/scripted/i);
  expect(panel).toHaveTextContent(/No consent is needed/);
  expect(within(panel).queryByRole("button")).not.toBeInTheDocument();
});

test("requesting a challenge posts the node and lists it with its label", async () => {
  setup();
  await userEvent.selectOptions(await screen.findByLabelText("Hypothesis to challenge"), "h1");
  await userEvent.click(screen.getByRole("button", { name: "Challenge my reasoning" }));
  await waitFor(() => expect(posts.find((p) => p.url === "/api/challenges")?.body).toEqual({ node_id: "h1" }));
  const list = await screen.findByRole("list", { name: "Challenges" });
  expect(list).toHaveTextContent("Scripted");
  expect(list).toHaveTextContent("What else could explain this?");
});

test("the challenge button needs a chosen hypothesis, and a 404 is shown as text", async () => {
  challengeStatus = 404;
  setup();
  const btn = await screen.findByRole("button", { name: "Challenge my reasoning" });
  expect(btn).toBeDisabled();
  await userEvent.selectOptions(screen.getByLabelText("Hypothesis to challenge"), "h1");
  await userEvent.click(btn);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be found/);
});

test("with no hypotheses, points the learner to Hypothesise", async () => {
  nodes = [];
  setup();
  expect(await screen.findByText(/Record a hypothesis first/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Challenge my reasoning" })).not.toBeInTheDocument();
});

test("when AI is available the notice precedes the consent buttons; grant, decline, withdraw post decisions", async () => {
  consent = { ...consent, ai_available: true };
  setup();
  const panel = await screen.findByRole("region", { name: "AI consent" });
  const notes = within(panel).getByRole("note", { name: "What would be sent" });
  expect(notes).toHaveTextContent("Nothing is sent before you consent.");
  expect(notes).toHaveTextContent("an external AI provider (not yet selected)");
  expect(within(panel).getByRole("list", { name: "Information that would be sent" })).toHaveTextContent("The hypothesis you pick.");
  const grant = within(panel).getByRole("button", { name: "Agree to send" });
  expect(notes.compareDocumentPosition(grant) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(panel).getByRole("button", { name: "Withdraw consent" })).toBeDisabled();

  await userEvent.click(grant);
  await waitFor(() => expect(within(panel).getByRole("status")).toHaveTextContent(/You have agreed/));
  await userEvent.click(within(panel).getByRole("button", { name: "Withdraw consent" }));
  await waitFor(() => expect(within(panel).getByRole("status")).toHaveTextContent(/withdrew/));
  await userEvent.click(within(panel).getByRole("button", { name: "Decline" }));
  await waitFor(() => expect(within(panel).getByRole("status")).toHaveTextContent(/declined/));
  expect(posts.filter((p) => p.url === "/api/consent").map((p) => p.body.decision)).toEqual(["grant", "withdraw", "decline"]);
});

test("the Challenge stage is unlocked in navigation and shows the challenge hint panel", async () => {
  setup();
  expect(await screen.findByRole("link", { name: "Challenge" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Hints" })).toBeInTheDocument();
});
