import { test, expect, request } from '@playwright/test';
import type { Page } from '@playwright/test';

const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = '/api/v1';

/** Sessions the live tests create, deleted again in afterAll. */
const createdSessions: string[] = [];

/** Click "Upload & Use" and remember the session it creates. */
async function uploadStaged(page: Page): Promise<void> {
  const created = page.waitForResponse(
    (r) => r.url().endsWith(`${API}/sessions`) && r.request().method() === 'POST',
  );
  await page.getByRole('button', { name: /Upload & Use/i }).click();
  const sid = (await (await created).json()).id;
  if (sid) createdSessions.push(sid);
}

/** Sign in through the UI with the built-in classroom account. */
async function login(page: Page) {
  await page.goto('/login');
  await page.locator('#username').fill('student01');
  await page.locator('#password').fill('Meta2b-2026');
  await page.getByRole('button', { name: /sign in/i }).click();
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 10000 });
}

/**
 * Stage a microbiome pipeline's example files on the Upload Now tab of the
 * data-source selector: tick the microbiome type, choose the pipeline, load
 * its example files, and wait until they are listed and can be uploaded.
 */
async function stagePipelineExamples(page: Page, pipeline: string, files: string[]) {
  await page.getByRole('tab', { name: /Upload Now/i }).click();
  await page.getByRole('checkbox', { name: /Microbiome abundance table/i }).check();
  await page.getByRole('combobox').click();
  await page.getByRole('option', { name: pipeline }).click();
  await page.getByRole('button', { name: /Load example files for this pipeline/i }).click();
  for (const file of files) {
    await expect(page.getByText(file, { exact: true })).toBeVisible({ timeout: 15000 });
  }
  await expect(page.getByRole('button', { name: /Upload & Use/i })).toBeEnabled();
}

test.describe('Upload Page', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/upload');
  });

  test('should render upload page elements', async ({ page }) => {
    await expect(page.getByTestId('upload-title')).toBeVisible();
    await expect(page.getByTestId('upload-desc')).toBeVisible();
    await expect(page.getByRole('tab', { name: /Upload Now/i })).toBeVisible();
    await expect(page.getByRole('tab', { name: /Example Data/i })).toBeVisible();
  });

  test('guests see a sign-in prompt and cannot open My Data', async ({ page }) => {
    // A fresh browser context is signed out, with or without the live backend.
    await expect(page.getByText(/browsing as a guest/i)).toBeVisible();
    await expect(page.locator('a[href="/login"]', { hasText: /sign in/i }).first()).toBeVisible();
    await expect(page.getByRole('tab', { name: /My Data/i })).toBeDisabled();
    // A demo dataset is loaded into a new session, and guests cannot create
    // one: the page used to promise the opposite and then fail silently.
    await expect(page.getByText(/demo datasets (work|stay)/i)).toHaveCount(0);
    test.skip(!LIVE, 'the demo loader needs the live backend');
    await page.getByRole('tab', { name: /Example Data/i }).click();
    await page.getByRole('button', { name: /^Microbiome/ }).click();
    await expect(page.getByRole('alert')).toContainText(/sign in first/i, { timeout: 20_000 });
  });

  test('should stage the example files of the QIIME 2 pipeline', async ({ page }) => {
    await stagePipelineExamples(page, 'QIIME 2 / BIOM', ['qiime_feature_table.biom', 'qiime_metadata.csv']);
  });

  test('should stage the example files of the 2bRAD-M pipeline', async ({ page }) => {
    await stagePipelineExamples(page, '2bRAD-M', [
      '2brad_m_species.csv',
      'metadata_gut.csv',
      '2brad_m_function.csv',
    ]);
  });

  test('should upload example files and show the session (live stack, signed in)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await stagePipelineExamples(page, 'QIIME 2 / BIOM', ['qiime_feature_table.biom', 'qiime_metadata.csv']);
    await uploadStaged(page);
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    // listed twice once the upload is done: under Current Session and in the Data Ready card
    await expect(page.getByText('qiime_feature_table.biom', { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/Session ID/i)).toBeVisible();
  });

  test('the Mothur example pipeline uploads with every file read (live stack)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await stagePipelineExamples(page, 'Mothur', [
      'mothur_otu_table.shared',
      'mothur_otu_taxonomy.taxonomy',
      'mothur_metadata.csv',
    ]);
    await uploadStaged(page);
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    // 100 OTUs x 30 samples in the shared file, 100 entries in the taxonomy file
    // (the taxonomy file used to be stored unparsed, with no row count)
    await expect(page.getByText('100 rows', { exact: true })).toHaveCount(2, { timeout: 15000 });
  });

  test('should proceed to inspection and on to filtering after upload (live stack)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await stagePipelineExamples(page, '2bRAD-M', ['2brad_m_species.csv', 'metadata_gut.csv', '2brad_m_function.csv']);
    await uploadStaged(page);
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    // the link used to point at /inspect, a route that does not exist: a blank page
    await page.getByRole('link', { name: /Data Inspection/i }).click();
    await expect(page).toHaveURL(/\/inspection$/);
    await expect(page.getByRole('heading', { name: 'Data Integrity Check' })).toBeVisible();
    // the species table (100 x 30) is the table shown, with all 30 samples in the metadata
    await expect(page.getByText('30/30 matched')).toBeVisible({ timeout: 30000 });
    await page.getByRole('button', { name: /Proceed to Filter/i }).click();
    await expect(page).toHaveURL(/\/filter$/);
    await expect(page.getByRole('heading', { name: 'Data Filtering' })).toBeVisible();
  });

  test('a relative-abundance table is not reported in reads (live stack)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await page.getByRole('tab', { name: /Upload Now/i }).click();
    await page.getByRole('checkbox', { name: /Microbiome abundance table/i }).check();
    await page.getByRole('checkbox', { name: /Grouping metadata/i }).check();
    // proportions, four genera per sample; S03 keeps only 60 % of its reads classified
    const table = [
      'Microbes\tS01\tS02\tS03\tS04',
      'Bacteroides\t0.5\t0.25\t0.3\t0.1',
      'Faecalibacterium\t0.3\t0.25\t0.18\t0.3',
      'Prevotella\t0.1\t0.25\t0.06\t0.3',
      'Bifidobacterium\t0.1\t0.25\t0.06\t0.3',
    ].join('\n');
    const metadata = ['#SampleID\tGroup', 'S01\tA', 'S02\tA', 'S03\tB', 'S04\tB'].join('\n');
    await page.locator('input[type="file"]').setInputFiles([
      { name: 'genera_proportions.tsv', mimeType: 'text/tab-separated-values', buffer: Buffer.from(table) },
      { name: 'metadata.tsv', mimeType: 'text/tab-separated-values', buffer: Buffer.from(metadata) },
    ]);
    await expect(page.getByText('genera_proportions.tsv', { exact: true })).toBeVisible();
    await uploadStaged(page);
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    await page.getByRole('link', { name: /Data Inspection/i }).click();
    // the page used to show "Total Reads 4", "Avg Reads/Sample 1" for this table
    await expect(page.getByText('Column Sum (mean)', { exact: true })).toBeVisible({ timeout: 30000 });
    await expect(page.getByText('0.60 – 1.00', { exact: true })).toBeVisible();
    await expect(page.getByText(/^Total Reads$/)).toHaveCount(0);
    await expect(page.getByText('4/4 matched')).toBeVisible();
  });

  test('a file the platform cannot read is refused with the reason shown (live stack)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await page.getByRole('tab', { name: /Upload Now/i }).click();
    await page.getByRole('checkbox', { name: /Microbiome abundance table/i }).check();
    await page.locator('input[type="file"]').first().setInputFiles({
      name: 'notes.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('this is not a table\n'),
    });
    await expect(page.getByText('notes.txt', { exact: true })).toBeVisible();
    await uploadStaged(page);
    // the server's sentence, not axios's "Request failed with status code 422"
    await expect(page.getByText(/Could not read 'notes.txt'/)).toBeVisible({ timeout: 30000 });
    await expect(page.getByText(/was not added to the session/)).toBeVisible();
    await expect(page.getByText('Data Ready', { exact: true })).toHaveCount(0);
  });

  test.afterAll(async () => {
    // every run used to leave its sessions behind until the account's quota filled up
    if (createdSessions.length === 0) return;
    const ctx = await request.newContext({ baseURL: BASE });
    const signedIn = await ctx.post(`${API}/auth/login`, {
      data: { username: 'student01', password: 'Meta2b-2026' },
    });
    const auth = { Authorization: `Bearer ${(await signedIn.json()).token}` };
    for (const sid of createdSessions) {
      await ctx.delete(`${API}/sessions/${sid}`, { headers: auth });
    }
    await ctx.dispose();
  });
});
