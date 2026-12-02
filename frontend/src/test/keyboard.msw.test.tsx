import { screen, waitFor, within } from "@testing-library/react";
import type { UserEvent } from "@testing-library/user-event";
import { EditorView } from "@codemirror/view";
import { readFileSync } from "node:fs";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";
import {
  consentAvailable, graphWithNode, levelsUnaided, makeRecord, makeReport, transferLocked,
} from "./handlers";
import { renderApp } from "./render";
import { server, useMsw } from "./server";

useMsw();

/** Press Tab until `target` has focus (fails if it is unreachable by keyboard). */
async function tabTo(user: UserEvent, target: HTMLElement, max = 120) {
  for (let i = 0; i < max; i++) {
    if (document.activeElement === target) return;
    await user.tab();
  }
  expect(target).toHaveFocus();
}

async function typeInEditor(text: string) {
  const content = await screen.findByRole("textbox", { name: /SQL/ });
  const view = EditorView.findFromDOM(content.closest(".cm-editor") as HTMLElement)!;
  view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: text } });
  return content;
}

describe("keyboard navigation", () => {
  it("the skip link is the first Tab stop and targets main", async () => {
    const { user } = renderApp("/brief");
    await screen.findByText("$12,345.00");
    await user.tab();
    const skip = screen.getByRole("link", { name: "Skip to main content" });
    expect(skip).toHaveFocus();
    expect(skip).toHaveAttribute("href", "#main");
    expect(document.getElementById("main")).not.toBeNull();
  });

  it("stage navigation works with Tab and Enter and moves focus to the page heading", async () => {
    const { user } = renderApp("/brief");
    await screen.findByText("$12,345.00");
    const nav = screen.getByRole("navigation", { name: "Stages" });
    await tabTo(user, within(nav).getByRole("link", { name: "Investigate" }));
    await user.keyboard("{Enter}");
    const heading = await screen.findByRole("heading", { level: 2, name: "Investigate" });
    await waitFor(() => expect(heading).toHaveFocus());
    expect(document.title).toMatch(/^Investigate/);
    // Shift+Tab goes back to the previous nav link.
    await user.tab({ shift: true });
    expect(document.activeElement).not.toBe(heading);
  });

  it("moves focus to the Schema heading on navigation, even while data is loading", async () => {
    server.use(
      http.get("/api/case/schema", async () => {
        await new Promise((r) => setTimeout(r, 150));
        return HttpResponse.json((await import("./handlers")).schema);
      }),
    );
    const { user } = renderApp("/brief");
    await screen.findByText("$12,345.00");
    const nav = screen.getByRole("navigation", { name: "Stages" });
    await tabTo(user, within(nav).getByRole("link", { name: "Schema" }));
    await user.keyboard("{Enter}");
    const heading = await screen.findByRole("heading", { level: 2, name: "Case data schema" });
    await waitFor(() => expect(heading).toHaveFocus());
    await screen.findByRole("heading", { level: 3, name: /./ });
    expect(heading).toHaveFocus();
  });

  it("runs a query with Ctrl+Enter in the editor, and Tab leaves the editor", async () => {
    let posted = "";
    server.use(http.post("/api/queries", async ({ request }) => {
      posted = ((await request.json()) as { sql_text: string }).sql_text;
      return HttpResponse.json(makeRecord({ rows: [[7]], columns: ["n"] }));
    }));
    const { user } = renderApp("/investigate");
    const content = await typeInEditor("SELECT 7");
    content.focus();
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(await screen.findByRole("cell", { name: "7" })).toBeInTheDocument();
    expect(posted).toBe("SELECT 7");
    content.focus();
    await user.tab();
    expect(document.activeElement?.closest(".cm-editor")).toBeNull();
    expect(screen.getByRole("button", { name: "Run" })).toHaveFocus();
  });

  it("selects a reasoning graph node by keyboard and opens its evidence panel", async () => {
    server.use(
      http.get("/api/reasoning-graph", () => HttpResponse.json(graphWithNode)),
      http.get("/api/queries", () => HttpResponse.json({ items: [makeRecord()] })),
    );
    const { user } = renderApp("/hypothesise");
    const node = await screen.findByRole("button", { name: /^hypothesis Refunds fan out/ });
    // The accessible name starts with the visible text (WCAG 2.5.3).
    expect(node.textContent).toMatch(/^hypothesis Refunds fan out/);
    await tabTo(user, node);
    await user.keyboard("{Enter}");
    expect(node).toHaveAttribute("aria-pressed", "true");
    const panel = await screen.findByRole("region", { name: "Node details" });
    expect(within(panel).getByRole("list", { name: "Evidence links" })).toHaveTextContent(
      "Shows duplicate rows",
    );
  });

  it("requests a hint by keyboard", async () => {
    let revealed = false;
    server.use(
      http.post("/api/hints", () => {
        revealed = true;
        return HttpResponse.json({
          hint: { hint_id: "h1", tier: 1, text: "Look at row counts.", phase: "investigation", stage: "investigate" },
          no_more_hints: false, message: null,
        });
      }),
      http.get("/api/assistance-levels", () =>
        HttpResponse.json(revealed
          ? { ...levelsUnaided, investigation: { level: "Light", hints: [
              { hint_id: "h1", tier: 1, text: "Look at row counts.", phase: "investigation", stage: "investigate" }] } }
          : levelsUnaided)),
    );
    const { user } = renderApp("/investigate");
    const button = await screen.findByRole("button", { name: "Request a hint" });
    await tabTo(user, button);
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Look at row counts.")).toBeInTheDocument();
  });

  it("submits a consent decision with Space", async () => {
    let decision = "";
    server.use(
      http.get("/api/consent", () => HttpResponse.json(consentAvailable)),
      http.post("/api/consent", async ({ request }) => {
        decision = ((await request.json()) as { decision: string }).decision;
        return HttpResponse.json({ ...consentAvailable, state: "declined" });
      }),
    );
    const { user } = renderApp("/challenge");
    await tabTo(user, await screen.findByRole("button", { name: "Decline" }));
    await user.keyboard(" ");
    await waitFor(() => expect(decision).toBe("decline"));
  });

  it("submits the report with the keyboard", async () => {
    let sent = false;
    server.use(http.post("/api/report", () => {
      sent = true;
      return HttpResponse.json(makeReport({
        outcome: "rejected_incomplete", message: "The report is incomplete.",
        missing_items: [{ code: "cause", label: "Selected cause" }],
      }));
    }));
    const { user } = renderApp("/report");
    await tabTo(user, await screen.findByRole("button", { name: "Submit report" }));
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("list", { name: "Missing items" })).toHaveTextContent("Selected cause");
    expect(sent).toBe(true);
  });

  it("starts the transfer challenge with the keyboard", async () => {
    let started = false;
    server.use(
      http.get("/api/transfer/status", () => HttpResponse.json({
        ...transferLocked, unlocked: true, started, locked_message: null,
      })),
      http.post("/api/transfer/start", () => {
        started = true;
        return HttpResponse.json({ started: true, newly_started: true, started_at: "2024-01-01T10:00:00Z" });
      }),
    );
    const { user } = renderApp("/transfer");
    await tabTo(user, await screen.findByRole("button", { name: "Start the transfer challenge" }));
    await user.keyboard("{Enter}");
    await tabTo(user, await screen.findByRole("button", { name: "Confirm and start" }));
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Your answer" })).toBeInTheDocument();
    expect(started).toBe(true);
  });
});

describe("every control has an accessible name", () => {
  const pages = ["/brief", "/schema", "/hypothesise", "/investigate", "/challenge", "/report", "/transfer", "/summary"];

  it.each(pages)("%s", async (path) => {
    server.use(
      http.get("/api/reasoning-graph", () => HttpResponse.json(graphWithNode)),
      http.get("/api/queries", () => HttpResponse.json({ items: [makeRecord()] })),
      http.get("/api/consent", () => HttpResponse.json(consentAvailable)),
      http.get("/api/transfer/status", () => HttpResponse.json({
        ...transferLocked, unlocked: true, started: true, locked_message: null })),
    );
    const { user } = renderApp(path);
    await screen.findAllByRole("heading", { level: 2 });
    // Wait for the data-dependent controls of each page to appear.
    if (path === "/hypothesise") {
      const node = await screen.findByRole("button", { name: /^hypothesis Refunds fan out/ });
      node.focus();
      await user.keyboard("{Enter}");
      await screen.findByRole("region", { name: "Node details" });
    }
    if (path === "/investigate") await screen.findByRole("button", { name: /View record q1/ });
    if (path === "/challenge") await screen.findByRole("button", { name: "Decline" });
    if (path === "/report") await screen.findByRole("combobox", { name: "Selected cause" });
    if (path === "/transfer") await screen.findByRole("button", { name: "Submit answer" });
    if (path === "/summary") await screen.findByRole("list", { name: "Hypothesis counts" });

    const controls = ["textbox", "combobox", "checkbox", "button", "link"].flatMap((role) =>
      screen.queryAllByRole(role));
    expect(controls.length).toBeGreaterThan(0);
    for (const c of controls) {
      expect(c, c.outerHTML.slice(0, 120)).toHaveAccessibleName();
      expect(c.getAttribute("aria-label") ?? "").not.toBe(" ");
    }
  });
});

describe("errors are text with what happened and what to do next", () => {
  it("query submission failure", async () => {
    server.use(http.post("/api/queries", () => new HttpResponse(null, { status: 500 })));
    const { user } = renderApp("/investigate");
    await user.click(await screen.findByRole("button", { name: "Run" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not be submitted/i);
    expect(alert).toHaveTextContent(/check your connection and run it again/i);
  });

  it("hypothesis form validation", async () => {
    const { user } = renderApp("/hypothesise");
    await user.click(await screen.findByRole("button", { name: "Record hypothesis" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/please provide a claim, a rationale, a confidence level before saving/i);
  });

  it("report submission failure", async () => {
    server.use(http.post("/api/report", () => new HttpResponse(null, { status: 500 })));
    const { user } = renderApp("/report");
    await user.click(await screen.findByRole("button", { name: "Submit report" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not be submitted/i);
    expect(alert).toHaveTextContent(/check your connection and try again/i);
  });

  it("session bootstrap failure", async () => {
    server.use(http.post("/api/session/bootstrap", () => new HttpResponse(null, { status: 503 })));
    renderApp("/brief");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not start your session/i);
    expect(alert).toHaveTextContent(/reload the page/i);
  });

  it("transfer status failure", async () => {
    server.use(http.get("/api/transfer/status", () => new HttpResponse(null, { status: 500 })));
    renderApp("/transfer");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/could not be loaded/i);
    expect(alert).toHaveTextContent(/reload the page/i);
  });
});

describe("visible focus", () => {
  // jsdom does not compute styles from stylesheets or paint focus rings, so this asserts
  // the CSS rule text as a proxy for the real :focus-visible behaviour.
  const css = readFileSync(`${process.cwd()}/src/styles.css`, "utf8");

  it("has a global :focus-visible rule with a visible outline", () => {
    const rule = css.match(/(^|\n)\s*:focus-visible\s*\{([^}]*)\}/);
    expect(rule).not.toBeNull();
    expect(rule![2]).toMatch(/outline:\s*[2-9]px solid/);
  });

  it("has focus-visible rules for graph node and node-list buttons", () => {
    expect(css).toMatch(/\.rf-node-button:focus-visible/);
    expect(css).toMatch(/\.node-list button:focus-visible/);
  });

  it("never removes the outline from interactive elements", () => {
    const removed = [...css.matchAll(/([^{}]+)\{[^}]*outline:\s*(none|0)\b[^}]*\}/g)].map((m) => m[1].trim());
    for (const selector of removed) {
      expect(selector).not.toMatch(/\b(a|button|input|select|textarea)\b/);
    }
  });
});
