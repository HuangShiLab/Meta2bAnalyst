import { test, expect } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';
import { deleteSessionsCreatedSince } from './helpers/sessions';

/**
 * plan-from-paper fallback card: when the LLM cannot read the paper and the
 * backend serves its saved plan for it, the plan card must say so (saved
 * plan, why, saved when, matched how) and still be a proposal to confirm.
 *
 * The response is intercepted, so no LLM call is made and the test runs
 * against any live stack.
 */

const PAPER_PDF = path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixtures', 'paper2agent_methods.pdf');

async function login(page: import('@playwright/test').Page) {
  await page.goto('/login');
  await page.locator('#username').fill('student01');
  await page.locator('#password').fill('Meta2b-2026');
  await page.getByRole('button', { name: /sign in/i }).click();
  await page.waitForURL((url) => !url.pathname.includes('/login'), { timeout: 10000 });
}

async function loadDemoMultiOmics(page: import('@playwright/test').Page) {
  await page.getByTestId('select-demo-dataset').click();
  await page.getByRole('option', { name: /^Multi-omics/ }).click();
  await expect(
    page.getByText(/Demo dataset "Multi-omics" is ready/)
  ).toBeVisible({ timeout: 120_000 });
}

const SAVED_PAYLOAD = {
  plan: {
    query: 'Reproduce the analysis workflow of Zhang et al. 2026, Microbiome (doi:10.1186/s40168-026-02405-w)',
    n_steps: 2,
    steps: [
      { id: 'step1_validate', module: 'data_validator', params: {}, depends_on: [], description: 'Validate uploaded tables and metadata alignment' },
      { id: 'step2_nmds', module: 'microbiome_nmds', params: { distance_metric: 'braycurtis' }, depends_on: ['step1_validate'], description: 'NMDS ordination' },
    ],
    estimated_time: '1 min',
    notes: ['Saved plan: the platform\'s plan for Zhang et al. 2026, Microbiome (doi:10.1186/s40168-026-02405-w), kept on 2026-11-30; the uploaded file was NOT re-read this time because the LLM was unavailable (LLM rate-limited (HTTP 429) after 3 backoff retries (100 s): 1302 The API rate limit reached).'],
  },
  explanation: {
    n_steps: 2,
    overview: 'This plan runs 2 steps.',
    steps: [
      { order: 1, id: 'step1_validate', module: 'data_validator', what: 'Validate uploaded tables and metadata alignment', category: 'validation', parameters: 'default parameters', inputs: '' },
      { order: 2, id: 'step2_nmds', module: 'microbiome_nmds', what: 'NMDS ordination', category: 'ordination', parameters: "distance_metric='braycurtis'", inputs: '', runs_after: ['step1_validate'] },
    ],
  },
  analyses_found: [],
  unmatched_analyses: ['envfit PCA biplot'],
  source: { type: 'pdf', filename: 'paper.pdf', chars: 24000 },
  plan_provenance: 'saved_plan',
  saved_plan: {
    id: 'zhang2026_multisite',
    title: 'Cross-body site microbial interactions influence the human plasma metabolome',
    citation: 'Zhang et al. 2026, Microbiome',
    doi: '10.1186/s40168-026-02405-w',
    saved: '2026-11-30',
    matched_by: 'title',
    reason: 'LLM rate-limited (HTTP 429) after 3 backoff retries (100 s): 1302 The API rate limit reached',
  },
  built_with: {
    kind: 'saved plan',
    model: null,
    provider: null,
    on: '2026-11-30',
    registry_modules: null,
    registry_modules_now: 80,
    how_it_was_made: 'Mapping written by hand from the paper\'s 13 methods sections on 2026-11-29',
  },
  confirmed: false,
  llm_cost_estimate: null,
  next_step: 'Review the plan; POST /agent/execute with this plan to run it.',
};

// a fresh reading: the same plan, read by a named model over the current registry
const FRESH_PAYLOAD = {
  ...SAVED_PAYLOAD,
  plan_provenance: 'llm',
  saved_plan: null,
  built_with: {
    kind: 'fresh reading of the uploaded file',
    model: 'some-model-1',
    provider: 'some-provider',
    on: '2026-12-29',
    registry_modules: 80,
    registry_modules_now: 80,
    how_it_was_made: null,
  },
};

let startedAt = '';

test.describe('plan-from-paper saved-plan card', () => {
  test.beforeAll(() => {
    startedAt = new Date().toISOString().slice(0, 19);
  });

  // each test loads the demo dataset, which makes a session: remove them
  test.afterAll(async () => {
    await deleteSessionsCreatedSince(startedAt);
  });

  test('a saved plan is announced as such and remains a proposal to confirm', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);
    await page.goto('/agent');

    // The backend is never asked (no LLM call): answer with a saved plan.
    await page.route('**/api/v1/agent/plan-from-paper', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(SAVED_PAYLOAD) })
    );
    // the executor's preview of the plan on this session: one correction, one refusal (mocked like the plan)
    await page.route('**/api/v1/agent/preview', (route) =>
      route.fulfill({
        status: 200, contentType: 'application/json',
        body: JSON.stringify({
          n_steps: 2, n_with_corrections: 1, n_refused: 1, not_previewed: 'the repair of a step that fails inside its module',
          steps: [
            { step: 'step1_validate', module: 'data_validator', corrections: [], refusal: null },
            { step: 'step2_nmds', module: 'microbiome_nmds', corrections: [{ parameter: 'distance_metric', from: 'bray', to: 'braycurtis', kind: 'metric_spelling' }],
              refusal: 'metadata column \'visit\' not found; the session\'s metadata holds: Host_ID, Visit' },
          ],
        }),
      })
    );
    await loadDemoMultiOmics(page);

    await expect(page.getByRole('button', { name: /Plan from paper/i })).toBeEnabled();
    await page.locator('input[type="file"][accept=".pdf"]').setInputFiles(PAPER_PDF);

    const card = page.getByText(/Saved plan/);
    await expect(card).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText(/the LLM could not read the paper this time \(LLM rate-limited \(HTTP 429\) after 3 backoff retries \(100 s\): 1302 The API rate limit reached\)/)).toBeVisible();
    await expect(page.getByText(/platform's stored plan for Zhang et al\. 2026, Microbiome \(saved 2026-11-30, matched by title\), not a fresh reading of the uploaded file/)).toBeVisible();
    // the card names when the plan was built and that the registry has grown since
    await expect(page.getByText(/Built without a recorded model on 2026-11-30 from the registry of that date; this deployment's registry holds 80 modules, and modules added since are not in the plan\. 2 steps \(1 min\)/)).toBeVisible();
    // the executor's corrections and the step it will refuse, shown before confirmation
    const preview = page.getByTestId('correction-preview');
    await expect(preview).toBeVisible({ timeout: 30_000 });
    await expect(preview).toContainText('Before anything runs, the executor will change 1 step and refuse 1 step on this session\'s data');
    await expect(preview).toContainText("step2_nmds (microbiome_nmds); `distance_metric`: `bray` → `braycurtis` (metric spelling); will be refused: metadata column 'visit' not found");
    // still the ordinary proposal: steps listed, confirm button present, nothing executed
    await expect(page.getByText('Review the steps below, then confirm to run:')).toBeVisible();
    await expect(page.locator('span', { hasText: 'data_validator' }).first()).toBeVisible();
    await expect(page.getByRole('button', { name: /Confirm & Run/i })).toBeVisible();
    await expect(page.getByText(/❌ Error:/)).toHaveCount(0);
    await page.getByRole('button', { name: /Cancel/i }).click().catch(() => {});
  });

  test('a fresh reading names the model that read the paper and the registry it read it over', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);
    await page.goto('/agent');
    await page.route('**/api/v1/agent/plan-from-paper', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(FRESH_PAYLOAD) })
    );
    await loadDemoMultiOmics(page);
    await expect(page.getByRole('button', { name: /Plan from paper/i })).toBeEnabled();
    await page.locator('input[type="file"][accept=".pdf"]').setInputFiles(PAPER_PDF);
    await expect(page.getByText(/Read by some-model-1 on 2026-12-29 under this deployment's registry of 80 modules\./)).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText(/Review the steps below, then confirm to run:/)).toBeVisible();
    await expect(page.getByText(/Saved plan/)).toHaveCount(0);
    await page.getByRole('button', { name: /Cancel/i }).click().catch(() => {});
  });

  test('a rate-limited unknown paper shows the backend explanation with retry advice', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);
    await page.goto('/agent');
    const detail = 'The LLM provider rate-limited the request (HTTP 429) after 3 backoff retries (100 s of waiting) -- provider said: 1302 busy. ' +
      'Options: (1) wait about 60 s and submit the paper again; (2) describe your goal in plain language instead - planning then falls back to the rule-based planner; ' +
      '(3) Papers with a saved plan are planned without the LLM: Zhang et al. 2026 (Microbiome). (4) if this keeps happening, the LLM account\'s balance needs checking by whoever owns the API key.';
    await page.route('**/api/v1/agent/plan-from-paper', (route) =>
      route.fulfill({ status: 503, contentType: 'application/json', body: JSON.stringify({ detail }) })
    );
    await loadDemoMultiOmics(page);
    await expect(page.getByRole('button', { name: /Plan from paper/i })).toBeEnabled();
    await page.locator('input[type="file"][accept=".pdf"]').setInputFiles(PAPER_PDF);

    await expect(page.getByText(/❌ Error: The LLM provider rate-limited the request/)).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText(/wait about 60 s and submit the paper again/)).toBeVisible();
    await expect(page.getByText(/Papers with a saved plan are planned without the LLM/)).toBeVisible();
    // the chat stays usable
    await expect(page.getByPlaceholder(/Describe your analysis goal/i)).toBeEnabled();
  });
});
