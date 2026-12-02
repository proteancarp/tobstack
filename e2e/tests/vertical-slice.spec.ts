import { expect, test, type Page } from "@playwright/test";

async function runQuery(page: Page, sql: string) {
  const editor = page.getByRole("textbox", { name: "SQL query" });
  await editor.click();
  await page.keyboard.press("ControlOrMeta+A");
  await page.keyboard.insertText(sql);
  const done = page.waitForResponse(
    (r) => r.url().endsWith("/api/queries") && r.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run", exact: true }).click();
  expect((await done).ok()).toBeTruthy();
}

test("vertical slice: brief, schema, query, error, audit feedback, history", async ({ page }) => {
  // Brief (Requirements 1.2, 1.4)
  await page.goto("/");
  await expect(page).toHaveURL(/\/brief$/);
  await expect(page.getByRole("heading", { level: 2 }).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Dashboard figure" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Finance dispute" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Business rules" })).toBeVisible();
  await expect(page.locator(".figure")).toContainText("$");

  // Schema
  await page.getByRole("link", { name: "Schema" }).click();
  await expect(page.getByRole("heading", { name: "Case data schema" })).toBeVisible();
  for (const table of ["customers", "orders", "order_items", "refunds"]) {
    await expect(page.getByRole("heading", { name: table, level: 3 })).toBeVisible();
  }
  await expect(page.getByRole("rowheader", { name: "discount_minor_units" })).toBeVisible();

  // Valid query returns real rows (Requirement 4.1)
  await page.getByRole("link", { name: "Investigate" }).click();
  await runQuery(page, "SELECT order_id, status FROM case_data.orders ORDER BY order_id LIMIT 5");
  const result = page.getByRole("region", { name: "Query result", exact: true });
  await expect(result).toContainText("Outcome: success");
  await expect(result.getByRole("columnheader", { name: "order_id" })).toBeVisible();
  await expect(result.getByRole("columnheader", { name: "status" })).toBeVisible();
  await expect(result.locator("tbody tr")).toHaveCount(5);
  await expect(result).toContainText("5 row(s).");
  // Audit feedback beside the result (Requirements 5.4, 7.4)
  const audit = result.getByRole("region", { name: "Audit feedback" });
  await expect(audit).toContainText(/Audit: /);

  // Failing query shows the error text (Requirement 4.9)
  await runQuery(page, "SELECT order_id / 0 FROM case_data.orders");
  await expect(result).toContainText("Outcome: error");
  await expect(result.getByRole("alert")).toContainText("The database reported an error");
  await expect(result.getByRole("alert")).toContainText(/division by zero/i);
  await expect(result.getByRole("region", { name: "Audit feedback" })).toContainText(/Audit: /);

  // Both attempts appear in the history
  const history = page.getByRole("list", { name: "Query history" });
  await expect(history.getByRole("listitem")).toHaveCount(2);
  await expect(history).toContainText("SELECT order_id, status FROM case_data.orders");
  await expect(history).toContainText("SELECT order_id / 0 FROM case_data.orders");
  await expect(history).toContainText("success");
  await expect(history).toContainText("error");

  // History survives a reload (same session cookie)
  await page.reload();
  await expect(
    page.getByRole("list", { name: "Query history" }).getByRole("listitem"),
  ).toHaveCount(2);
});
