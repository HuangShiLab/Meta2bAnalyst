import { test, expect, request, type Page } from '@playwright/test';
import fs from 'fs';
import path from 'path';

/**
 * Full module regression against the live Docker stack.
 *
 * Covers every analysis module reachable from the four analysis pages:
 *   Microbiome (20) · Multi-omics (13) · Multi-site (4) · Strain (4)
 *
 * Each test drives the real UI: pick the module, click its Run button,
 * require a 2xx POST, wait for the spinner to clear, and require that no
 * error alert appears. Run with:
 *
 *   E2E_BASE_URL=http://localhost:8080 npx playwright test e2e/modules.spec.ts --workers=1
 *
 * Sessions are provisioned over the API in beforeAll with the repo's
 * example data (Huang mBio 261-sample set + strain2bscan 30-sample set).
 */

const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = `${BASE}/api/v1`;
// Playwright runs specs from the frontend/ directory; the repo root is one up.
const REPO = path.resolve(process.cwd(), '..');
const SAMPLE = {
  metadata: path.join(REPO, 'sample_data/microbiome/Matched_metadata_261.tsv'),
  featureTable: path.join(REPO, 'sample_data/microbiome/Matched_microbes_abd_261.tsv'),
  metabolome: path.join(REPO, 'sample_data/metabolome/Matched_metabolites_abd_261.txt'),
  strain: path.join(REPO, 'backend/examples/strain2bscan_output.csv'),
  multiSite: path.join(REPO, 'sample_data/multi-site-multi-omics'),
};

const RUN_TIMEOUT = 240_000;
// A 999-permutation test takes about one minute on the hosted x86 runner and up to
// four on an arm64 host under load (the Huang session, 261 x 1125): give it room.
const SLOW_MODULES: Record<string, number> = { '/^Run Sparse CCA$/': 600_000 };

let token = '';
let mainSession = '';
let strainSession = '';
let multiSiteSession = '';
let twoBradSession = '';
let humann3Session = '';
let clinicalSession = '';
let otherTableSession = '';

async function upload(
  ctx: Awaited<ReturnType<typeof request.newContext>>,
  sid: string,
  fileType: string,
  name: string,
  buffer: Buffer,
) {
  const res = await ctx.post(`${API}/sessions/${sid}/upload`, {
    headers: { Authorization: `Bearer ${token}` },
    multipart: { file: { name, mimeType: 'application/octet-stream', buffer }, file_type: fileType },
  });
  expect(res.status(), `upload ${fileType}`).toBeLessThan(300);
}

/** Inject auth token + active session before the app boots. */
async function openPage(page: Page, sid: string, route: string) {
  await page.addInitScript(
    ([t, s]) => {
      localStorage.setItem('token', t);
      localStorage.setItem(
        'meta2banalyst-auth',
        JSON.stringify({ state: { token: t, user: null }, version: 0 }),
      );
      localStorage.setItem(
        'meta2banalyst-session',
        JSON.stringify({ state: { sessionId: s }, version: 0 }),
      );
    },
    [token, sid],
  );
  page.on('pageerror', (e) => {
    throw new Error(`pageerror on ${route}: ${e.message.slice(0, 200)}`);
  });
  await page.goto(route, { waitUntil: 'networkidle' });
  // Pages with a DataSourceSelector gate their analysis UI behind an explicit
  // "Use Current Data" confirmation even when the session already has files.
  const useCurrent = page.getByRole('button', { name: /use current data/i });
  try {
    await useCurrent.waitFor({ state: 'visible', timeout: 8_000 });
    if (await useCurrent.isEnabled()) await useCurrent.click();
  } catch {
    // Page has no data-source gate (e.g. upload flow) — nothing to confirm.
  }
}

/**
 * Click a Run button inside the active tab panel and assert the analysis
 * succeeds: 2xx POST, spinner clears, no error alert.
 */
async function runModule(page: Page, runLabel: RegExp, urlHint: string, timeoutMs: number = RUN_TIMEOUT) {
  // Note: pages now render two tablists (data source + analysis); the run
  // button label only exists inside the analysis panel, so match it globally.
  const btn = page.getByRole('button', { name: runLabel }).first();
  await expect(btn).toBeVisible({ timeout: 15_000 });
  await expect(btn).toBeEnabled();
  // Debug aid: log every API POST so failures show what actually fired.
  const dbg = (r: import('@playwright/test').Response) => {
    if (r.request().method() === 'POST' && r.url().includes('/api/')) {
      console.log(`[api-post] ${r.status()} ${r.url()}`);
    }
  };
  page.on('response', dbg);
  // A click can land on a button the page is about to re-render (a dataset switch from the
  // previous test still settling): the click is performed and no request follows. Wait for the
  // request, not the response, and click again as a user would; a slow module keeps its full
  // budget because only the request is awaited here.
  const isTheRequest = (r: { url(): string; method(): string }) => r.url().includes(urlHint) && r.method() === 'POST';
  let resp: import('@playwright/test').Response | null = null;
  for (let attempt = 1; attempt <= 3 && !resp; attempt++) {
    const reqPromise = page.waitForRequest(isTheRequest, { timeout: 20_000 });
    await btn.click();
    const req = await reqPromise.catch(() => null);
    if (!req) {
      console.log(`[runModule] click ${attempt} on ${runLabel} sent no request; clicking again`);
      await expect(btn).toBeEnabled({ timeout: 15_000 });
      continue;
    }
    resp = await req.response();
  }
  page.off('response', dbg);
  expect(resp, `POST for ${runLabel}`).not.toBeNull();
  expect(resp!.status(), `POST ${resp!.url()}`).toBeLessThan(300);
  await expect(page.locator('.animate-spin')).toHaveCount(0, { timeout: timeoutMs });
  await page.waitForTimeout(500);
  const alerts = (await page.locator('[role="alert"]').allTextContents()).join(' ');
  expect(alerts, `error alert after ${String(runLabel)}`).not.toMatch(/fail|error/i);
}

/**
 * The counterpart of runModule: an analysis the data cannot support must be
 * refused with an explanation, not a crash. Asserts the 4xx, the visible
 * sentence, and that the page itself threw nothing (no unhandled rejection).
 */
async function runModuleExpectingRefusal(page: Page, runLabel: RegExp, urlHint: string, explanation: RegExp) {
  const btn = page.getByRole('button', { name: runLabel }).first();
  await expect(btn).toBeVisible({ timeout: 15_000 });
  await expect(btn).toBeEnabled();
  const respPromise = page.waitForResponse(
    (r) => r.url().includes(urlHint) && r.request().method() === 'POST',
    { timeout: RUN_TIMEOUT },
  );
  await btn.click();
  const resp = await respPromise;
  expect(resp.status(), `POST ${resp.url()}`).toBeGreaterThanOrEqual(400);
  expect(resp.status(), `POST ${resp.url()}`).toBeLessThan(500);
  await expect(page.locator('.animate-spin')).toHaveCount(0, { timeout: RUN_TIMEOUT });
  await expect(page.locator('[role="alert"]')).toContainText(explanation, { timeout: 15_000 });
}

test.describe('Module regression (live stack)', () => {
  test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(Number(process.env.E2E_TEST_TIMEOUT || RUN_TIMEOUT + 60_000));

  test.beforeAll(async () => {
    const ctx = await request.newContext({ baseURL: BASE });
    const login = await ctx.post(`${API}/auth/login`, {
      data: { username: 'student01', password: 'Meta2b-2026' },
    });
    expect(login.status()).toBeLessThan(300);
    token = (await login.json()).token;
    const auth = { Authorization: `Bearer ${token}` };

    // Main session: microbiome + metabolome + metadata (Huang mBio set).
    const s1 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules' } });
    mainSession = (await s1.json()).id;
    await upload(ctx, mainSession, 'metadata', 'Matched_metadata_261.tsv', fs.readFileSync(SAMPLE.metadata));
    await upload(ctx, mainSession, 'feature_table', 'Matched_microbes_abd_261.tsv', fs.readFileSync(SAMPLE.featureTable));
    await upload(ctx, mainSession, 'metabolome', 'Matched_metabolites_abd_261.txt', fs.readFileSync(SAMPLE.metabolome));

    // Strain session: strain2bscan output + a synthetic two-group metadata.
    const s2 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-strain' } });
    strainSession = (await s2.json()).id;
    const strainCsv = fs.readFileSync(SAMPLE.strain, 'utf8');
    const sampleIds = [...new Set(
      strainCsv.trim().split('\n').slice(1).map((line) => line.split(',')[0]),
    )];
    const metaCsv = 'sample_id,Group\n' +
      sampleIds.map((id, i) => `${id},${i % 2 === 0 ? 'Case' : 'Control'}`).join('\n') + '\n';
    await upload(ctx, strainSession, 'metadata', 'strain_metadata.csv', Buffer.from(metaCsv));
    await upload(ctx, strainSession, 'strain', 'strain2bscan_output.csv', fs.readFileSync(SAMPLE.strain));

    // Multi-site session: the saliva + urine demo, uploaded in the order the
    // demo loader uses (one microbiome table and one metadata file per site).
    const s3 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-multisite' } });
    multiSiteSession = (await s3.json()).id;
    for (const [fileType, name] of [
      ['microbiome', 'Urine_microbiome_GTDB_abd.txt'],
      ['microbiome', 'Saliva_microbiome_GTDB_abd.txt'],
      ['metabolome', 'metabolome_neg_saliva_renamed.csv'],
      ['metabolome', 'metabolome_pos_saliva_renamed.csv'],
      ['metadata', 'Urine_metadata.txt'],
      ['metadata', 'Saliva_metadata.txt'],
    ] as const) {
      await upload(ctx, multiSiteSession, fileType, name, fs.readFileSync(path.join(SAMPLE.multiSite, name)));
    }

    // One body site with clinical metadata, in the style of a longitudinal
    // cohort (iPOP): no column is named like a body site, and the columns with
    // the fewest levels are a group, a condition and a sex.
    const s4 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-clinical' } });
    clinicalSession = (await s4.json()).id;
    const huangMeta = fs.readFileSync(SAMPLE.metadata, 'utf8').trim().split('\n');
    const header = huangMeta[0].split('\t');
    const hostAt = header.indexOf('Host_ID');
    const clinicalRows = huangMeta.slice(1).map((line, i) => {
      const id = line.split('\t')[0];
      const host = hostAt >= 0 ? line.split('\t')[hostAt] : `H${i}`;
      return [id, host, i % 3 === 0 ? 'Non-healthy' : 'Healthy', ['Infection', 'Immunization', 'Weight_change'][i % 3],
              i % 2 === 0 ? 'F' : 'M'].join('\t');
    });
    const clinicalMeta = '#SampleID\tHost_ID\tGroup\tCondition\tGender\n' + clinicalRows.join('\n') + '\n';
    await upload(ctx, clinicalSession, 'metadata', 'clinical_metadata.tsv', Buffer.from(clinicalMeta));
    await upload(ctx, clinicalSession, 'feature_table', 'Matched_microbes_abd_261.tsv', fs.readFileSync(SAMPLE.featureTable));

    // The same metadata over a different feature table (the metabolites): the
    // dataset a user switches to on an analysis page without leaving it.
    const s5 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-other-table' } });
    otherTableSession = (await s5.json()).id;
    await upload(ctx, otherTableSession, 'metadata', 'Matched_metadata_261.tsv', fs.readFileSync(SAMPLE.metadata));
    await upload(ctx, otherTableSession, 'feature_table', 'Matched_metabolites_abd_261.txt', fs.readFileSync(SAMPLE.metabolome));

    await ctx.dispose();
  });

  // Every run used to leave its sessions behind: the classroom account's
  // storage quota (500 MB) filled up and the demo datasets could no longer
  // be loaded (HTTP 413 on upload).
  test.afterAll(async () => {
    const ctx = await request.newContext({ baseURL: BASE });
    for (const sid of [mainSession, strainSession, multiSiteSession, clinicalSession, otherTableSession]) {
      if (sid) await ctx.delete(`${API}/sessions/${sid}`, { headers: { Authorization: `Bearer ${token}` } });
    }
    await ctx.dispose();
  });

  // ------------------------------------------------------------------
  // Microbiome page — 20 modules
  // ------------------------------------------------------------------
  test.describe('Microbiome page', () => {
    const community = [
      'Alpha Diversity', 'Beta Diversity', 'Composition', 'PERMANOVA',
      'Rarefaction', 'Taxonomy Bar', 'Core Microbiome',
    ];
    for (const label of community) {
      test(`community: ${label}`, async ({ page }) => {
        await openPage(page, mainSession, '/microbiome');
        await page.getByTestId('tab-community').click();
        await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: label }).first().click();  // label text is unique to the analysis panel
        await runModule(page, /run analysis/i, '/analyze/');
      });
    }
    test('community: alpha diversity exports PNG, SVG and PDF', async ({ page }) => {
      // The export path shares the plotly chunk the charts load; each button
      // must hand the browser a real file.
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-community').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'Alpha Diversity' }).first().click();
      await runModule(page, /run analysis/i, '/analyze/');
      for (const [button, file] of [['PNG', 'figure.png'], ['SVG', 'figure.svg'], ['PDF', 'analysis_result.pdf']] as const) {
        const [download] = await Promise.all([
          page.waitForEvent('download'),
          page.getByRole('button', { name: button }).first().click(),
        ]);
        expect(download.suggestedFilename()).toBe(file);
        expect(await download.failure()).toBeNull();
      }
    });

    const diffMethods = [
      'Wilcoxon rank-sum', 'LEfSe (LDA Effect Size)',
      'ANCOM-BC (composition-aware)', 'MaAsLin3 (multivariate)',
    ];
    // LEfSe and MaAsLin3 have no published implementation on this server:
    // they run only after an explicit opt-in, and the result is labelled.
    const approximation = new Set(['LEfSe (LDA Effect Size)', 'MaAsLin3 (multivariate)']);
    for (const method of diffMethods) {
      test(`differential: ${method}`, async ({ page }) => {
        await openPage(page, mainSession, '/microbiome');
        await page.getByTestId('tab-differential').click();
        const panel = page.getByRole('tabpanel', { name: /differential analysis/i });
        await panel.getByRole('combobox').first().click();
        await page.getByRole('option', { name: method }).click();
        if (approximation.has(method)) {
          // the server refuses without the opt-in; the worker's reason is shown
          const refused = page.waitForResponse((r) => r.url().includes('/analyze/differential') && r.request().method() === 'POST');
          await page.getByRole('button', { name: /run analysis/i }).first().click();
          await refused;
          await expect(page.locator('[role="alert"]')).toContainText(/allow_approximation/, { timeout: RUN_TIMEOUT });
          await page.locator('[role="alert"]').first().waitFor({ state: 'hidden', timeout: 15_000 }).catch(() => undefined);
          await page.getByTestId('approximation-opt-in').getByRole('checkbox').check();
        }
        // Pairwise methods on a >2-level column need an explicit contrast;
        // pick the first two levels when the selectors appear.
        const refSelect = page.getByTestId('select-diff-reference');
        if (await refSelect.isVisible().catch(() => false)) {
          await refSelect.click();
          await page.getByRole('option').first().click();
          await page.getByTestId('select-diff-comparison').click();
          await page.getByRole('option').first().click();
        }
        await runModule(page, /run analysis/i, '/analyze/');
        if (approximation.has(method)) {
          await expect(page.getByTestId('engine-notice')).toContainText(/Python approximation/);
        }
      });
    }

    // UniFrac needs a phylogenetic tree; the option used to compute
    // Bray-Curtis under that name. It must no longer be offered.
    test('beta diversity: UniFrac is not offered', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-community').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'Beta Diversity' }).first().click();
      const metric = page.locator('[role="tabpanel"][data-state="active"]').getByRole('combobox').first();
      await metric.click();
      await expect(page.getByRole('option', { name: /unifrac/i })).toHaveCount(0);
      await expect(page.getByRole('option', { name: /Aitchison|Jaccard|Bray-Curtis/i }).first()).toBeVisible();
      await page.keyboard.press('Escape');
    });

    // PICRUSt2 functional prediction is intentionally rejected by the
    // backend (_guard_unvalidated: mock reference database) — not tested.
    test('network: Correlation Network', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-network').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'Correlation Network' }).first().click();
      await runModule(page, /run analysis/i, '/analyze/');
    });

    // KEGG pathways need a KO-indexed functional table. The sample data is a
    // genus table, so the honest outcome is the explanation in the alert --
    // never a 500 (which used to surface as "Request failed with status
    // code 500" and aborted this serial file).
    test('network: KEGG Pathway Analysis (genus table -> explanation)', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-network').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'KEGG Pathway Analysis' }).first().click();
      await runModuleExpectingRefusal(page, /run analysis/i, '/analyze/pathway', /needs a KO-indexed functional table/);
    });

    const advanced = [
      'Dimensionality Reduction', 'Hierarchical Clustering',
      'Songbird', 'WGCNA', 'Enterotype',
    ];
    for (const label of advanced) {
      test(`advanced: ${label}`, async ({ page }) => {
        await openPage(page, mainSession, '/microbiome');
        await page.getByTestId('tab-advanced').click();
        await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: label }).first().click();  // label text is unique to the analysis panel
        await runModule(page, /run analysis/i, '/analyze/');
      });
    }

    // The in-house CLR test, not the R package (the result used to be stamped
    // "R::ALDEx2" because the package is installed) -- and the default column
    // "Visit" has seven levels while Welch's t-test compares two. The page
    // used to send no pair and show a "Welch t-test" result that the server
    // had computed as Kruskal-Wallis across all seven, dropping `comparisons`.
    test('advanced: ALDEx2-style (a pair is named; the engine is said)', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-advanced').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'ALDEx2-style' }).first().click();
      const refSelect = page.getByTestId('select-aldex2-reference');
      await expect(refSelect).toBeVisible();
      // no pair chosen yet: Run stays disabled and says why (nothing is sent)
      const run = page.getByRole('button', { name: /run analysis/i }).first();
      await expect(run).toBeDisabled();
      await expect(page.getByTestId('run-blocked-reason')).toContainText(/"Visit" has 7 groups and Welch's t-test compares two/);
      await refSelect.click();
      await page.getByRole('option', { name: 'T1', exact: true }).click();
      await page.getByTestId('select-aldex2-case').click();
      await page.getByRole('option', { name: 'T4', exact: true }).click();
      await expect(run).toBeEnabled();
      const sent = page.waitForRequest((r) => r.url().includes('/analyze/aldex2') && r.method() === 'POST');
      await runModule(page, /run analysis/i, '/analyze/aldex2');
      expect((await sent).postDataJSON().comparisons).toEqual(['T1', 'T4']);  // [reference, test]
      await expect(page.getByTestId('engine-notice')).toContainText('python::aldex2-style');
      await expect(page.getByTestId('engine-notice')).toContainText(/Python approximation/);
      // what the Statistics card says the test was and compared
      const tile = (name: string) =>  // the value under a labelled tile of the Statistics card
        page.locator('p.uppercase', { hasText: new RegExp(`^${name}$`) }).locator('xpath=following-sibling::p[1]');
      await expect(tile('test method')).toHaveText('welch');
      await expect(tile('reference group')).toHaveText('T1');
      await expect(tile('test group')).toHaveText('T4');
    });

    // Three or more groups and no pair: the Kruskal-Wallis test is an explicit
    // choice on the page, and the result says which groups it covered.
    test('advanced: ALDEx2-style (Kruskal-Wallis is an explicit choice)', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-advanced').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'ALDEx2-style' }).first().click();
      await page.getByRole('combobox').filter({ hasText: 'Welch t-test' }).click();
      await page.getByRole('option', { name: /Kruskal-Wallis \(all 7 groups\)/ }).click();
      await expect(page.getByTestId('select-aldex2-reference')).toHaveCount(0);
      await runModule(page, /run analysis/i, '/analyze/aldex2');
      const tile = (name: string) =>  // the value under a labelled tile of the Statistics card
        page.locator('p.uppercase', { hasText: new RegExp(`^${name}$`) }).locator('xpath=following-sibling::p[1]');
      await expect(tile('test method')).toHaveText('kruskal');
      await expect(page.getByText('test note')).toHaveCount(0);
    });

    // Source tracking needs samples marked 'source' / 'sink' in a metadata
    // column; the sample data has none. It used to "succeed" by taking the
    // first sample as the sink and every other sample as its own source.
    test('advanced: Source Tracking (FEAST) (no source/sink column -> explanation)', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      await page.getByTestId('tab-advanced').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'Source Tracking (FEAST)' }).first().click();
      await runModuleExpectingRefusal(page, /run analysis/i, '/analyze/source-tracking', /which samples are sources and which are sinks/);
    });

    // The result cache was keyed by analysis + parameters only. Switching to
    // another dataset on this page (My Data) and running the same analysis
    // with the same parameters showed the previous dataset's numbers: no
    // request was made at all.
    test('switching to another dataset re-runs the analysis instead of showing the previous result', async ({ page }) => {
      await openPage(page, mainSession, '/microbiome');
      const shannonP = () =>
        page.locator('p.uppercase', { hasText: /^SHANNON PVALUE$/i }).locator('xpath=following-sibling::p[1]');
      const runAlphaByGroup = async () => {
        await page.locator('[role="tabpanel"][data-state="active"]').getByRole('combobox').first().click();
        await page.getByRole('option', { name: 'Group', exact: true }).click();
        await page.getByRole('button', { name: /^Run Analysis$/ }).click();
      };
      await runAlphaByGroup();
      await expect(shannonP()).toBeVisible({ timeout: RUN_TIMEOUT });
      const firstP = (await shannonP().innerText()).trim();

      await page.getByRole('tab', { name: /My Data/i }).click();
      await page.getByRole('button', { name: /e2e-modules-other-table/ }).first().click();
      const posted = page.waitForResponse(
        (r) => r.request().method() === 'POST' && r.url().includes(`/sessions/${otherTableSession}/analyze/alpha-diversity`),
        { timeout: 30_000 },
      );
      await runAlphaByGroup();
      expect((await posted).status()).toBeLessThan(300);
      await expect(shannonP()).not.toHaveText(firstP, { timeout: RUN_TIMEOUT });
    });
  });

  // ------------------------------------------------------------------
  // Multi-omics page — 13 modules (each has a dedicated run button)
  //
  // The page now uses the shared DataSourceSelector; openPage() confirms
  // "Use Current Data" and the analysis tabs appear directly.
  // ------------------------------------------------------------------
  test.describe('Multi-omics page', () => {
    async function prepareMultiOmics(page: Page) {
      await openPage(page, mainSession, '/multi-omics');
      await expect(
        page.getByRole('tab', { name: /individual omics/i })
      ).toBeVisible({ timeout: 30_000 });
    }

    const tabs: Record<string, RegExp[]> = {
      'Individual Omics': [
        /^Run PCoA$/, /^Run PCA$/, /^Run PERMANOVA$/,
        /^Run Metabolome Markers$/, /^Run Microbiome Markers$/,
      ],
      Integration: [
        /^Run Procrustes$/, /^Run Mantel$/, /^Run Sparse CCA$/,
        /^Run RDA$/, /^Run O2PLS$/, /^Run MOFA\+$/, /^Run DIABLO$/,
      ],
      'Feature-level': [/^Run Heatmap$/],
    };
    for (const [tab, buttons] of Object.entries(tabs)) {
      for (const runLabel of buttons) {
        const budget = SLOW_MODULES[String(runLabel)] ?? RUN_TIMEOUT;
        test(`${tab} / ${String(runLabel)}`, async ({ page }) => {
          test.setTimeout(budget + 60_000);
          await prepareMultiOmics(page);
          await page.getByRole('tab', { name: new RegExp(tab, 'i') }).click();
          await runModule(page, runLabel, '/analyze/', budget);
        });
      }
    }
  });

  // ------------------------------------------------------------------
  // Multi-site page — 4 modules
  //
  // On the Huang session (261 samples; plaque A/B as sites, Host_ID as
  // subject, Visit as time) all four analyses apply.
  // ------------------------------------------------------------------
  test.describe('Multi-site page (Huang session)', () => {
    const tabs = ['tab-comparison', 'tab-markers', 'tab-temporal', 'tab-network'];
    for (const tabId of tabs) {
      test(`${tabId}`, async ({ page }) => {
        await openPage(page, mainSession, '/multi-site');
        await page.getByTestId(tabId).click();
        await runModule(page, /run analysis/i, '/api/');
      });
    }
  });

  // ------------------------------------------------------------------
  // Multi-site page on the saliva + urine demo (cross-sectional: no time
  // column). The page used to default to columns that do not exist in this
  // metadata (Site/Subject/Visit) and to reference sites (Oral) that are not
  // in the data.
  // ------------------------------------------------------------------
  test.describe('Multi-site page (saliva + urine demo)', () => {
    test('columns are mapped from the metadata', async ({ page }) => {
      await openPage(page, multiSiteSession, '/multi-site');
      await expect(page.getByTestId('select-subject-column')).toContainText(/none/i);
      await expect(page.getByTestId('select-time-column')).toContainText(/none/i);
    });

    for (const tabId of ['tab-comparison', 'tab-markers', 'tab-network']) {
      test(`${tabId}`, async ({ page }) => {
        await openPage(page, multiSiteSession, '/multi-site');
        await page.getByTestId(tabId).click();
        await runModule(page, /run analysis/i, '/api/');
      });
    }

    test('tab-temporal: no time column, so the run is disabled with the reason', async ({ page }) => {
      await openPage(page, multiSiteSession, '/multi-site');
      await page.getByTestId('tab-temporal').click();
      const run = page.getByTestId('multi-site-run');
      await expect(run).toBeDisabled();
      await expect(page.getByText(/no time\/visit column/i)).toBeVisible();
    });
  });

  // ------------------------------------------------------------------
  // Multi-site page on a single-site session with clinical metadata: nothing
  // is named like a body site, so the page's default site column is a guess
  // (the two-level disease status). It says so next to the selector.
  // ------------------------------------------------------------------
  test.describe('Multi-site page (single-site clinical session)', () => {
    test('a guessed site column is flagged', async ({ page }) => {
      await openPage(page, clinicalSession, '/multi-site');
      const note = page.getByTestId('site-column-guessed');
      await expect(note).toBeVisible();
      await expect(note).toContainText(/“Group” was selected because it has the fewest levels/);
      await expect(note).toContainText('a disease status, a sex or a treatment arm is not a site');
    });

    test('a site-named column clears the note', async ({ page }) => {
      await openPage(page, multiSiteSession, '/multi-site');
      await expect(page.getByTestId('site-column-guessed')).toHaveCount(0);
    });
  });

  // ------------------------------------------------------------------
  // Strain page — 4 modules (strain2bscan session)
  // ------------------------------------------------------------------
  test.describe('Strain page', () => {
    for (const tab of ['Composition', 'Diversity', 'Differential', 'Network']) {
      test(`${tab}`, async ({ page }) => {
        await openPage(page, strainSession, '/strain');
        await page.getByRole('tab', { name: new RegExp(`^${tab}$`, 'i') }).click();
        await runModule(page, /run analysis/i, '/strain');
      });
    }
  });

  // ------------------------------------------------------------------
  // Upload page example pipelines (backend/examples, staged by "Use example
  // data"; the function tables go up as file type "function")
  // ------------------------------------------------------------------
  test.describe('Upload page example pipelines', () => {
    const EX = path.join(REPO, 'backend/examples');

    test.beforeAll(async () => {
      const ctx = await request.newContext({ baseURL: BASE });
      const auth = { Authorization: `Bearer ${token}` };
      const s1 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-2brad' } });
      twoBradSession = (await s1.json()).id;
      for (const [fileType, name] of [
        ['microbiome', '2brad_m_species.csv'],
        ['metadata', 'metadata_gut.csv'],
        ['function', '2brad_m_function.csv'],
      ] as const) {
        await upload(ctx, twoBradSession, fileType, name, fs.readFileSync(path.join(EX, name)));
      }
      const s2 = await ctx.post(`${API}/sessions`, { headers: auth, data: { name: 'e2e-modules-humann3' } });
      humann3Session = (await s2.json()).id;
      for (const [fileType, name] of [
        ['function', 'humann3_pathabundance.tsv'],
        ['metadata', 'humann3_metadata.tsv'],
      ] as const) {
        await upload(ctx, humann3Session, fileType, name, fs.readFileSync(path.join(EX, name)));
      }
      await ctx.dispose();
    });

    test.afterAll(async () => {
      const ctx = await request.newContext({ baseURL: BASE });
      for (const sid of [twoBradSession, humann3Session]) {
        if (sid) await ctx.delete(`${API}/sessions/${sid}`, { headers: { Authorization: `Bearer ${token}` } });
      }
      await ctx.dispose();
    });

    const api = () => request.newContext({ baseURL: BASE, extraHTTPHeaders: { Authorization: `Bearer ${token}` } });

    test('2bRAD-M: the #NAME table keeps its species names', async () => {
      // the header row used to be dropped as a comment: 83 unnamed features x 29 samples
      const ctx = await api();
      const res = await ctx.post(`${API}/sessions/${twoBradSession}/analyze/differential`, {
        data: { group_column: 'group', parameters: { test_method: 'wilcoxon', pvalue_threshold: 0.05, p_adj_method: 'BH' } },
      });
      expect(res.status(), await res.text()).toBeLessThan(300);
      const rows = (await res.json()).result_data.all_features as Array<{ feature: string }>;
      expect(rows).toHaveLength(100);
      expect(rows.map((r) => r.feature).every((f) => f.startsWith('s__'))).toBe(true);
      await ctx.dispose();
    });

    test('2bRAD-M: the KEGG page enriches the uploaded KO table', async () => {
      const ctx = await api();
      const res = await ctx.post(`${API}/sessions/${twoBradSession}/analyze/pathway`, { data: { group_column: 'group' } });
      expect(res.status(), await res.text()).toBeLessThan(300);
      const data = (await res.json()).result_data;
      expect(data.engine).toContain('KEGG REST');
      expect(data.n_ko_features).toBe(50);
      expect(data.is_demo).toBe(false);
      await ctx.dispose();
    });

    test('HUMAnN3: the pages analyse the pathway table, KEGG explains why it cannot', async () => {
      const ctx = await api();
      const pcoa = await ctx.post(`${API}/sessions/${humann3Session}/analyze/pcoa`, {
        data: { parameters: { metric: 'braycurtis', ordination: 'pcoa' }, group_column: 'Bleeding' },
      });
      expect(pcoa.status(), await pcoa.text()).toBeLessThan(300);
      const kegg = await ctx.post(`${API}/sessions/${humann3Session}/analyze/pathway`, { data: { group_column: 'Bleeding' } });
      expect(kegg.status()).toBe(400);
      expect((await kegg.json()).detail).toContain('rows are pathway ids');
      await ctx.dispose();
    });

    test('Microbiome page: the KEGG panel sends the chosen grouping variable', async ({ page }) => {
      await openPage(page, twoBradSession, '/microbiome');
      await page.getByTestId('tab-network').click();
      await page.locator('[role="tabpanel"][data-state="active"] label', { hasText: 'KEGG Pathway Analysis' }).first().click();
      await expect(page.getByTestId('select-kegg-group')).toContainText('group');
      // the request carries the grouping variable the server builds the foreground from
      const sent = page.waitForRequest((r) => r.url().includes('/analyze/pathway') && r.method() === 'POST');
      await runModule(page, /run analysis/i, '/analyze/pathway');
      expect((await sent).postDataJSON().group_column).toBe('group');
    });
  });
});
