import { test, expect, request } from '@playwright/test';
import fs from 'fs';
import path from 'path';

/**
 * "My Data" lists every dataset of the account, not the first hundred. The list endpoint answers a
 * page of a hundred at a time, oldest first, and the data source selector read one page: on an
 * account holding a hundred datasets already (each run of the sample-data acceptance harness left
 * its sessions behind) a dataset created afterwards could not be chosen on an analysis page at all
 * (2026-12-29: the no-key stack's classroom account, where the browser suite failed on exactly this).
 *
 *   E2E_BASE_URL=http://localhost:8080 npx playwright test e2e/my_data_paging.spec.ts --workers=1
 */
const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = `${BASE}/api/v1`;
const REPO = path.resolve(process.cwd(), '..');

test.describe('My Data (live stack)', () => {
  test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');

  test('a dataset created after a hundred others is listed under My Data and can be chosen', async ({ page }) => {
    test.setTimeout(240_000);  // a hundred sessions are created over the API before the page opens
    const ctx = await request.newContext({ baseURL: BASE });
    const auth = await ctx.post(`${API}/auth/login`, { data: { username: 'student01', password: 'Meta2b-2026' } });
    expect(auth.status()).toBeLessThan(300);
    const token = (await auth.json()).token as string;
    const headers = { Authorization: `Bearer ${token}` };
    const created: string[] = [];
    const make = async (name: string, withData = false) => {
      const r = await ctx.post(`${API}/sessions`, { headers, data: { name } });
      expect(r.status(), `create ${name}`).toBeLessThan(300);
      const id = (await r.json()).id as string;
      created.push(id);
      if (withData) {
        for (const [fileType, file] of [['metadata', 'Matched_metadata_261.tsv'], ['feature_table', 'Matched_microbes_abd_261.tsv']] as const) {
          const up = await ctx.post(`${API}/sessions/${id}/upload`, {
            headers,
            multipart: { file_type: fileType, file: { name: file, mimeType: 'application/octet-stream', buffer: fs.readFileSync(path.join(REPO, 'sample_data/microbiome', file)) } },
          });
          expect(up.status(), `upload ${file}`).toBeLessThan(300);
        }
      }
      return id;
    };
    // the page needs a session with data to open on; the dataset under test is created after a hundred empty ones
    const active = await make(`e2e-my-data-paging-active-${Date.now()}`, true);
    for (let i = 0; i < 100; i++) await make(`e2e-my-data-paging-${i}`);
    const targetName = `e2e-my-data-paging-target-${Date.now()}`;
    const target = await make(targetName, true);
    await ctx.dispose();

    try {
      await page.addInitScript(
        ([t, s]) => {
          localStorage.setItem('token', t);
          localStorage.setItem('meta2banalyst-auth', JSON.stringify({ state: { token: t, user: null }, version: 0 }));
          localStorage.setItem('meta2banalyst-session', JSON.stringify({ state: { sessionId: s }, version: 0 }));
        },
        [token, active],
      );
      await page.goto('/microbiome');
      await page.getByRole('tab', { name: /My Data/i }).click();
      const button = page.getByRole('button', { name: new RegExp(targetName) }).first();
      await expect(button, 'the newest dataset is listed under My Data').toBeVisible({ timeout: 60_000 });
      await button.click();
      await expect(page.getByText('Current', { exact: true })).toBeVisible({ timeout: 30_000 });
    } finally {
      const cleanup = await request.newContext({ baseURL: BASE });
      for (const sid of created) await cleanup.delete(`${API}/sessions/${sid}`, { headers });
      await cleanup.dispose();
    }
  });
});
