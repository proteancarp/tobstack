import { expect, test, type Page } from "@playwright/test";

// Final learner-journey smoke test (Requirement 13.1). Drives the UI only. The correct figure is
// derived by running a correct net-sales query and reading the result table, never hardcoded.

const DASHBOARD_SQL =
  "/*Q-DASH*/ WITH gross AS (SELECT COALESCE(SUM(oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)), 0)::bigint AS gross_minor_units " +
  "FROM case_data.order_items AS oi JOIN case_data.orders AS o ON o.order_id = oi.order_id WHERE o.status = 'Completed'), " +
  "fanned_refunds AS (SELECT COALESCE(SUM(r.amount_minor_units), 0)::bigint AS refund_minor_units " +
  "FROM case_data.refunds AS r JOIN case_data.orders AS o ON o.order_id = r.order_id " +
  "JOIN case_data.order_items AS oi ON oi.order_id = o.order_id WHERE o.status = 'Completed' AND r.status = 'Completed') " +
  "SELECT gross.gross_minor_units - fanned_refunds.refund_minor_units AS net_sales_minor_units FROM gross CROSS JOIN fanned_refunds";

const REFERENCE_SQL =
  "/*Q-REF*/ WITH gross AS (SELECT COALESCE(SUM(oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)), 0)::bigint AS gross_minor_units " +
  "FROM case_data.order_items AS oi WHERE oi.order_id IN (SELECT o.order_id FROM case_data.orders AS o WHERE o.status = 'Completed')), " +
  "refunds_total AS (SELECT COALESCE(SUM(r.amount_minor_units), 0)::bigint AS refund_minor_units FROM case_data.refunds AS r " +
  "WHERE r.status = 'Completed' AND r.order_id IN (SELECT o.order_id FROM case_data.orders AS o WHERE o.status = 'Completed')) " +
  "SELECT gross.gross_minor_units - refunds_total.refund_minor_units AS net_sales_minor_units FROM gross CROSS JOIN refunds_total";

const FANOUT_SQL =
  "/*Q-FANOUT*/ SELECT r.order_id, COUNT(*) AS rows_after_join FROM case_data.refunds AS r " +
  "JOIN case_data.order_items AS oi ON oi.order_id = r.order_id GROUP BY r.order_id HAVING COUNT(*) > 1 ORDER BY 2 DESC LIMIT 10";

// One query per distractor, in the order the Report page lists them is resolved by marker below.
const DISTRACTOR_QUERIES = [
  { marker: "Q-ORDSTATUS", sql: "/*Q-ORDSTATUS*/ SELECT status, COUNT(*) AS orders FROM case_data.orders GROUP BY status ORDER BY status" },
  { marker: "Q-REFSTATUS", sql: "/*Q-REFSTATUS*/ SELECT status, COUNT(*) AS refunds, SUM(amount_minor_units) AS total FROM case_data.refunds GROUP BY status ORDER BY status" },
  { marker: "Q-NULLDISC", sql: "/*Q-NULLDISC*/ SELECT SUM(CASE WHEN discount_minor_units IS NULL THEN 1 ELSE 0 END) AS null_discounts, COUNT(*) AS items FROM case_data.order_items" },
  { marker: "Q-NOREFUND", sql: "/*Q-NOREFUND*/ SELECT COUNT(*) AS completed_without_refund FROM case_data.orders AS o WHERE o.status = 'Completed' AND NOT EXISTS (SELECT 1 FROM case_data.refunds AS r WHERE r.order_id = o.order_id)" },
  { marker: "Q-SINGLEITEM", sql: "/*Q-SINGLEITEM*/ SELECT r.order_id, COUNT(*) AS refunds FROM case_data.refunds AS r WHERE r.order_id IN (SELECT order_id FROM case_data.order_items GROUP BY order_id HAVING COUNT(*) = 1) GROUP BY r.order_id HAVING COUNT(*) > 1 LIMIT 10" },
];

const TRANSFER_SQL =
  "SELECT c.customer_segment AS Customer_Segment, SUM(g.amount - COALESCE(rf.amount, 0))::bigint AS Net_Revenue_Minor_Units " +
  "FROM (SELECT oi.order_id, SUM(oi.quantity * oi.unit_price_minor_units - COALESCE(oi.discount_minor_units, 0)) AS amount " +
  "FROM case_data.order_items AS oi GROUP BY oi.order_id) AS g " +
  "JOIN case_data.orders AS o ON o.order_id = g.order_id AND o.status = 'Completed' " +
  "JOIN case_data.customers AS c ON c.customer_id = o.customer_id " +
  "LEFT JOIN (SELECT r.order_id, SUM(r.amount_minor_units) AS amount FROM case_data.refunds AS r WHERE r.status = 'Completed' GROUP BY r.order_id) AS rf " +
  "ON rf.order_id = o.order_id GROUP BY c.customer_segment ORDER BY c.customer_segment";

async function fillEditor(page: Page, label: string, sql: string) {
  const editor = page.getByRole("textbox", { name: label, exact: true });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.insertText(sql);
}

async function runQuery(page: Page, sql: string) {
  await fillEditor(page, "SQL query", sql);
  const done = page.waitForResponse(
    (r) => r.url().endsWith("/api/queries") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run", exact: true }).click();
  expect((await done).ok()).toBeTruthy();
  const result = page.getByRole("region", { name: "Query result", exact: true });
  await expect(result).toContainText("Outcome: success");
  return result;
}

async function selectNode(page: Page, claimFragment: string) {
  await page
    .getByRole("list", { name: "Reasoning nodes" })
    .getByRole("button", { name: new RegExp(`^Select .*${claimFragment}`) })
    .click();
  await expect(page.getByRole("region", { name: "Node details" })).toBeVisible();
}

async function linkEvidence(page: Page, markers: string[], note: string) {
  const form = page.getByRole("form", { name: "Link evidence" });
  for (const m of markers) {
    await form.getByRole("checkbox", { name: new RegExp(`\\*${m}\\*/`) }).check();
  }
  await form.getByLabel("Note", { exact: true }).fill(note);
  await form.getByRole("button", { name: "Link evidence", exact: true }).click();
  await expect(
    page.getByRole("region", { name: "Node details" }).getByRole("list", { name: "Evidence links" }),
  ).toContainText(note);
}

async function recordHypothesis(page: Page, claim: string, rationale: string) {
  await page.locator("#new-claim").fill(claim);
  await page.locator("#new-rationale").fill(rationale);
  await page.locator("#new-confidence").selectOption("Medium");
  await page.getByRole("button", { name: "Record hypothesis", exact: true }).click();
}

test("learner journey: brief to transfer to summary", async ({ page }) => {
  test.setTimeout(180_000);
  const claimA = "Refunds with a non-Completed status are deducted from net sales";
  const claimB = "Refunds are joined to order items before summing so they are counted once per item";

  // 1. Brief
  await page.goto("/");
  await expect(page).toHaveURL(/\/brief$/);
  await expect(page.getByRole("heading", { name: "Dashboard figure" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Finance dispute" })).toBeVisible();
  // Transfer is locked and its assistance level is not shown as Unaided.
  const levels = page.getByRole("group", { name: "Assistance levels" });
  await expect(levels).toContainText("Transfer assistance: Not attempted");

  // 2. Hypothesis
  await nav(page, "Hypothesise");
  await recordHypothesis(page, claimA, "The dashboard may be subtracting refunds that never completed.");
  await expect(page.getByRole("list", { name: "Reasoning nodes" })).toContainText("non-Completed");

  // 3. Queries: dashboard (audit finding), correct net sales (read the figure), evidence queries
  await nav(page, "Investigate");
  const dash = await runQuery(page, DASHBOARD_SQL);
  const audit = dash.getByRole("region", { name: "Audit feedback" });
  await expect(audit).toContainText("Audit: Findings");
  await expect(audit).toContainText("R1");

  const ref = await runQuery(page, REFERENCE_SQL);
  await expect(ref.getByRole("columnheader", { name: "net_sales_minor_units" })).toBeVisible();
  const figureText = (await ref.locator("tbody tr td").first().innerText()).trim();
  expect(figureText).toMatch(/^-?\d+$/);
  const correct = BigInt(figureText);

  await runQuery(page, FANOUT_SQL);
  for (const d of DISTRACTOR_QUERIES) await runQuery(page, d.sql);

  // 4. Link evidence to hypothesis A (refund status query)
  await nav(page, "Hypothesise");
  await selectNode(page, "non-Completed");
  await linkEvidence(page, ["Q-REFSTATUS"], "Refund status counts show which statuses exist");

  // 5. Scripted challenge
  await nav(page, "Challenge");
  await page.getByLabel("Hypothesis to challenge").selectOption({ index: 1 });
  await page.getByRole("button", { name: "Challenge my reasoning", exact: true }).click();
  const challenges = page.getByRole("list", { name: "Challenges" });
  await expect(challenges).toContainText("Scripted");
  await expect(challenges.locator("blockquote").first()).toContainText("?");

  // 6. Falsify A, then branch to B and support it
  await nav(page, "Hypothesise");
  await selectNode(page, "non-Completed");
  const statusForm = page.getByRole("form", { name: "Change status" });
  await statusForm.getByLabel("New status", { exact: true }).selectOption("Falsified");
  await statusForm.getByRole("checkbox", { name: /Refund status counts/ }).check();
  await statusForm
    .getByLabel("Interpretation", { exact: true })
    .fill("Completed-only filtering does not close the gap, so this is not the cause.");
  await statusForm.getByRole("button", { name: "Change status", exact: true }).click();
  await expect(page.getByRole("list", { name: "Reasoning nodes" })).toContainText("Falsified");

  await page.locator('textarea[id^="br-"][id$="-claim"]').fill(claimB);
  await page.locator('textarea[id^="br-"][id$="-rationale"]').fill("Fan-out would inflate refunds on multi-item orders.");
  await page.locator('select[id^="br-"][id$="-confidence"]').selectOption("High");
  await page.getByRole("button", { name: "Start branch", exact: true }).click();
  await expect(page.getByRole("list", { name: "Reasoning nodes" })).toContainText("branch: Refunds are joined");

  await selectNode(page, "Refunds are joined");
  await linkEvidence(page, ["Q-DASH", "Q-REF", "Q-FANOUT"], "Joined refunds repeat per item row");
  const supportForm = page.getByRole("form", { name: "Change status" });
  await supportForm.getByLabel("New status", { exact: true }).selectOption("Supported");
  await supportForm.getByRole("checkbox", { name: /Joined refunds repeat/ }).first().check();
  await supportForm
    .getByLabel("Interpretation", { exact: true })
    .fill("Orders with several items repeat their refunds in the dashboard join.");
  await supportForm.getByRole("button", { name: "Change status", exact: true }).click();
  await expect(page.getByRole("list", { name: "Reasoning nodes" })).toContainText("Supported");

  // 7. Report: wrong figure first, then the figure read from the result table
  await nav(page, "Report");
  await page.getByLabel("Selected cause", { exact: true }).selectOption("refund_fan_out_join");
  await page
    .getByLabel("Explanation", { exact: true })
    .fill("The dashboard joins refunds to order items before summing, so each refund repeats per item row.");
  for (const m of ["Q-FANOUT", "Q-DASH", "Q-REF"]) {
    await page.getByRole("group", { name: "Supporting queries for your selected cause" })
      .getByRole("checkbox", { name: new RegExp(`\\*${m}\\*/`) }).check();
  }
  const groups = page.getByRole("group", { name: /^Evidence against:/ });
  await expect(groups).toHaveCount(5);
  for (let i = 0; i < 5; i++) {
    const g = groups.nth(i);
    const marker = DISTRACTOR_QUERIES[i].marker;
    // The Report page lists distractors in the candidate order; match each to its query by index.
    const value = await g.locator("option", { hasText: marker }).getAttribute("value");
    expect(value).toBeTruthy();
    await g.locator("select").selectOption(value!);
    await g.locator("textarea").fill(`Checked with ${marker}: this does not explain the discrepancy.`);
  }
  const figureInput = page.getByLabel("Corrected net sales figure (integer cents)", { exact: true });
  const submit = page.getByRole("button", { name: "Submit report", exact: true });
  const result = page.getByRole("region", { name: "Report result", exact: true });

  await figureInput.fill((correct + 1n).toString());
  await submit.click();
  await expect(result).toContainText("does not match");
  await expect(page.getByRole("region", { name: "Reconciliation reveal" })).toHaveCount(0);
  await expect(result).not.toContainText(correct.toString());

  await figureInput.fill(correct.toString());
  await submit.click();
  const reveal = page.getByRole("region", { name: "Reconciliation reveal" });
  await expect(reveal).toBeVisible();
  await expect(reveal).toContainText(`${correct.toString()} cents`);
  await expect(reveal).toContainText("Discrepancy");

  // 8. Transfer: starts as Not attempted, then start and submit a correct answer
  await nav(page, "Transfer");
  await expect(levels).toContainText("Transfer assistance: Not attempted");
  await page.getByRole("button", { name: "Start the transfer challenge", exact: true }).click();
  await page.getByRole("button", { name: "Confirm and start", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Your answer" })).toBeVisible();
  await expect(levels).toContainText("Transfer assistance: Unaided");

  await fillEditor(page, "Transfer answer SQL", TRANSFER_SQL);
  const answered = page.waitForResponse(
    (r) => r.url().endsWith("/api/transfer/answer") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Submit answer", exact: true }).click();
  expect((await answered).ok()).toBeTruthy();
  await expect(page.getByRole("region", { name: "Transfer outcome" }).getByRole("heading", { level: 3 }))
    .toContainText("Outcome: matched");

  // 9. Summary
  await nav(page, "Summary");
  await expect(page.getByRole("heading", { name: "Completion summary" })).toBeVisible();
  const counts = page.getByRole("list", { name: "Hypothesis counts" });
  await expect(counts).toContainText(/Hypotheses: [2-9]/);
  await expect(counts).toContainText("Falsified: 1");
  await expect(page.getByText("Latest report: Matched")).toBeVisible();
  await expect(page.getByRole("region", { name: "Investigation", exact: true })).toContainText(
    "Assistance level: Unaided",
  );
  const transfer = page.getByRole("region", { name: "Transfer", exact: true });
  await expect(transfer).toContainText("Assistance level: Unaided");
  await expect(page.getByText(/Transfer outcome:\s*Matched/)).toBeVisible();
});

async function nav(page: Page, name: string) {
  await page.getByRole("navigation", { name: "Stages" }).getByRole("link", { name, exact: true }).click();
}
