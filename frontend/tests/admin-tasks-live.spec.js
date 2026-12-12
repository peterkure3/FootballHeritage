import { test, expect } from "@playwright/test";
import process from "node:process";

test("admin panel runs every allowed task in dry-run mode through the real backend", async ({
  page,
}) => {
  test.skip(
    !process.env.ADMIN_TASK_TEST_TOKEN,
    "Requires the disposable admin-task HTTP fixture",
  );
  test.setTimeout(180000);
  await page.addInitScript(
    ({ token, user }) => {
      sessionStorage.setItem("token", token);
      sessionStorage.setItem("betting_user_data", JSON.stringify(user));
    },
    {
      token: process.env.ADMIN_TASK_TEST_TOKEN,
      user: JSON.parse(process.env.ADMIN_TASK_TEST_USER),
    },
  );
  // Only unrelated dashboard evidence is stubbed. All task, auth and policy
  // requests go through the real Rust API, private Python API and CLI worker.
  await page.route("**/prediction-dashboard/**", (route) =>
    route.fulfill({
      status: 503,
      json: { detail: "Unrelated evidence excluded from task verification" },
    }),
  );
  await page.goto("/admin/dashboard");
  const panel = page.getByRole("region", {
    name: "Pipeline and backend actions",
  });
  await expect(
    panel.getByRole("checkbox", { name: "Dry run", exact: true }),
  ).toBeChecked();
  const tasks = [
    "daily",
    "daily-local",
    "markets",
    "weekly",
    "report",
    "backend-sync",
  ];
  for (const task of tasks) {
    await panel.getByLabel("Task", { exact: true }).selectOption(task);
    const button = panel.getByRole("button", {
      name: "Run dry run",
      exact: true,
    });
    await expect(button).toBeEnabled({ timeout: 30000 });
    const response = page.waitForResponse(
      (result) =>
        result.url().endsWith("/admin-operations/runs") &&
        result.request().method() === "POST",
    );
    await button.click();
    const submitted = await response;
    expect(submitted.status()).toBe(202);
    const receipt = await submitted.json();
    const row = panel.locator(`tbody tr[data-run-id="${receipt.id}"]`);
    await expect(row.locator("td").nth(1)).toHaveText("Dry run");
    await expect(row.locator("td").nth(2)).toHaveText("succeeded", {
      timeout: 45000,
    });
    await expect(row).toContainText("Dry run completed");
    await row.getByText("View steps").click();
    await expect(row.locator("li").first()).toBeVisible();
  }
  await panel.getByRole("checkbox", { name: "Dry run", exact: true }).uncheck();
  await expect(
    panel.getByRole("button", { name: "Run task", exact: true }),
  ).toBeDisabled();
  await panel.getByRole("checkbox", { name: "Dry run", exact: true }).check();
  await page.reload();
  await expect(panel.locator("tbody tr")).toHaveCount(6);
  await expect(panel.getByRole("alert")).toHaveCount(0);
  await panel.screenshot({
    path: "../stages/03-build/output/admin-task-dry-run-desktop.png",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await panel.screenshot({
    path: "../stages/03-build/output/admin-task-dry-run-mobile.png",
  });
});
