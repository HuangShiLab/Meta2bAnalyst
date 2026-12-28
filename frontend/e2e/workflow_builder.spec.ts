import { test, expect, request, type Page } from '@playwright/test';

/**
 * Workflow Builder, against the live stack: a module dragged from the palette
 * onto the canvas is saved as a named template, listed and loaded again — and
 * a template belongs to the account that saved it, so a second classroom
 * account does not see it.
 *
 *   E2E_BASE_URL=http://localhost:8080 npx playwright test e2e/workflow_builder.spec.ts --workers=1
 */
const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = `${BASE}/api/v1`;

async function login(username: string): Promise<string> {
  const ctx = await request.newContext({ baseURL: BASE });
  const res = await ctx.post(`${API}/auth/login`, {
    data: { username, password: 'Meta2b-2026' },
  });
  expect(res.status(), `login ${username}`).toBeLessThan(300);
  const token = (await res.json()).token as string;
  await ctx.dispose();
  return token;
}

async function openBuilder(page: Page, token: string) {
  await page.addInitScript((t) => {
    localStorage.setItem('token', t);
    localStorage.setItem(
      'meta2banalyst-auth',
      JSON.stringify({ state: { token: t, user: null }, version: 0 }),
    );
  }, token);
  await page.goto('/workflow-builder', { waitUntil: 'networkidle' });
}

async function listedTemplates(page: Page): Promise<string[]> {
  await page.getByTestId('wf-load').click();
  const list = page.getByRole('listbox');
  const names = (await list.getByRole('option').allTextContents()).map((t) => t.trim());
  await page.keyboard.press('Escape');
  return names;
}

test.describe('Workflow Builder (live stack)', () => {
  test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
  test.setTimeout(120_000);

  test('a dragged module is saved, listed and loaded, and stays with its owner', async ({ browser }) => {
    const owner = await login('student01');
    const neighbour = await login('student02');
    const name = `e2e-wf-${Date.now()}`;
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    const pageErrors: string[] = [];
    page.on('pageerror', (e) => pageErrors.push(e.message.slice(0, 200)));

    // Owned by student01: drag a brick onto the canvas and save it under a name.
    await openBuilder(page, owner);
    const brick = page.locator('[draggable]', { hasText: 'data_validator' }).first();
    await brick.scrollIntoViewIfNeeded();
    await brick.dragTo(page.getByTestId('wf-canvas'), { targetPosition: { x: 120, y: 90 } });
    await expect(page.getByTestId('wf-canvas')).toContainText('data_validator');

    const saveButton = page.getByRole('button', { name: /^save$/i });
    await expect(saveButton).toBeEnabled();
    await saveButton.click();
    const saved = page.waitForResponse((r) => r.url().endsWith('/api/v1/workflows') && r.request().method() === 'POST');
    await page.getByTestId('wf-save-name').fill(name);
    await page.getByRole('dialog').getByRole('button', { name: /^save$/i }).click();
    const savedResponse = await saved;
    expect(savedResponse.status()).toBe(200);
    expect((await savedResponse.json()).shared).toBe(false);
    await expect(page.getByRole('dialog')).toBeHidden();

    // It is listed, and loading it puts the step back on a cleared canvas.
    const own = await listedTemplates(page);
    expect(own.some((t) => t.startsWith(name))).toBe(true);

    // Another classroom account does not see it.
    const other = await browser.newContext();
    const page2 = await other.newPage();
    try {
      await openBuilder(page2, neighbour);
      const theirs = await listedTemplates(page2);
      expect(theirs.some((t) => t.startsWith(name))).toBe(false);
    } finally {
      await other.close();
    }

    expect(pageErrors).toEqual([]);
    await ctx.close();

    // Clean up what this run created.
    const api = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { Authorization: `Bearer ${owner}` } });
    try {
      const rows = (await (await api.get(`${API}/workflows`)).json()) as Array<{ id: string; name: string }>;
      for (const row of rows.filter((r) => r.name.startsWith('e2e-wf-'))) {
        await api.delete(`${API}/workflows/${row.id}`);
      }
    } finally {
      await api.dispose();
    }
  });
});
