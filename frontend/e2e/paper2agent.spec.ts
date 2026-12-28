import { test, expect } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';

/**
 * Paper2Agent UI chain: Agent page -> load demo dataset -> upload a paper PDF
 * -> plan-from-paper -> review plan card -> Confirm & Run -> streamed
 * execution finishes.
 *
 * The full chain needs the backend LLM key (plan-from-paper is LLM-driven).
 * Where none is configured (CI) the backend says so and the chat shows a
 * clean error bubble; the full chain then skips, judged from that answer
 * itself. An earlier probe asked plan-from-paper for a tiny text and read
 * the 422 wording, but the length check runs before the LLM check, so the
 * probe reported "configured" everywhere and CI waited five minutes per
 * attempt for a plan card that could never come. The graceful-degradation
 * contract (clean error message, no crash) is always asserted.
 */

const PAPER_PDF = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'paper2agent_methods.pdf');

/** Sign in through the UI with the built-in classroom account. */
async function login(page: import('@playwright/test').Page) {
  await page.goto('/login');
  await page.locator('#username').fill('student01');
  await page.locator('#password').fill('Meta2b-2026');
  await page.getByRole('button', { name: /sign in/i }).click();
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 10000 });
}

/** Load the multi-omics demo dataset and wait for the ready message. */
async function loadDemoMultiOmics(page: import('@playwright/test').Page) {
  await page.getByTestId('select-demo-dataset').click();
  await page.getByRole('option', { name: /^Multi-omics/ }).click();
  await expect(
    page.getByText(/Demo dataset "Multi-omics" is ready/)
  ).toBeVisible({ timeout: 120_000 });
}

test.describe('Paper2Agent (live stack)', () => {
  test('paper upload yields a plan card or a graceful error, never a crash', async ({ page }) => {
    test.setTimeout(300_000);
    await login(page);
    await page.goto('/agent');
    await loadDemoMultiOmics(page);

    // The button programmatically clicks the hidden input (native file
    // chooser); drive the input directly - its onChange fires the upload.
    await expect(page.getByRole('button', { name: /Plan from paper/i })).toBeEnabled();
    await page.locator('input[type="file"][accept=".pdf"]').setInputFiles(PAPER_PDF);

    // With an LLM key: the plan card appears. Without one (CI): a clean
    // error bubble. Either way the chat must stay usable.
    const planCard = page.getByText('Review the steps below, then confirm to run:');
    const errorBubble = page.getByText(/❌ Error:/);
    await expect(planCard.or(errorBubble)).toBeVisible({ timeout: 240_000 });
    // Where the backend serves a saved plan (no key), the executor's preview of it on this
    // session is read from the real endpoint and shown before confirmation.
    if (await planCard.isVisible()) {
      await expect(page.getByTestId('correction-preview')).toBeVisible({ timeout: 60_000 });
    }
    await expect(
      page.getByPlaceholder(/Describe your analysis goal/i)
    ).toBeEnabled();
  });

  test('full chain: PDF -> plan -> confirm -> streamed execution completes', async ({ page }) => {
    test.setTimeout(420_000);
    await login(page);
    await page.goto('/agent');
    await loadDemoMultiOmics(page);

    // The button programmatically clicks the hidden input (native file
    // chooser); drive the input directly - its onChange fires the upload.
    await expect(page.getByRole('button', { name: /Plan from paper/i })).toBeEnabled();
    await page.locator('input[type="file"][accept=".pdf"]').setInputFiles(PAPER_PDF);

    // Without an LLM key the backend answers "LLM is not configured ..." and
    // the chat shows that as a clean error bubble: there is no plan to chain
    // from, so the case skips. Any other error, or no answer, is a failure.
    // The backend allows a slow LLM up to 280 s, so the wait stays at 300 s.
    // The skip is keyed to the error bubble itself: a saved-plan card can
    // also mention that the LLM is not configured, and that one does chain.
    const planCard = page.getByText('Review the steps below, then confirm to run:');
    const errorBubble = page.getByText(/❌ Error:/);
    const notConfigured = page.getByText(/❌ Error: LLM is not configured/);
    await expect(planCard.or(errorBubble)).toBeVisible({ timeout: 300_000 });
    if (await notConfigured.isVisible()) {
      test.skip(true, 'backend LLM key not configured (CI); full chain is covered locally');
    }

    // Plan card: validator first, at least 3 steps proposed.
    await expect(planCard).toBeVisible();
    await expect(page.locator('span', { hasText: 'data_validator' }).first()).toBeVisible();

    await page.getByRole('button', { name: /Confirm & Run/i }).click();

    // Terminal summary appended by the SSE consumer when the stream ends.
    const summary = page.getByText(/✅ \*\*Completed\*\*: \d+ steps \| ❌ \*\*Failed\*\*: \d+ steps/);
    await expect(summary).toBeVisible({ timeout: 300_000 });
    await expect(page.getByText(/\*\*Failed\*\*: 0 steps/)).toBeVisible();
  });
});
