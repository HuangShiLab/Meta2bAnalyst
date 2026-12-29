import { test, expect, request, type Page, type Locator } from '@playwright/test';
import { mkdirSync, writeFileSync } from 'fs';
import * as path from 'path';

/**
 * Workflow Builder, the canvas's own path: a plan a user draws — bricks dragged
 * from the palette, parameters typed in the panel, nodes moved — is saved and
 * loaded again through the page's own Save and Load controls, and what the page
 * serializes after the load is compared with what it serialized before it.
 * For every plan:
 *
 *   A  drawn on the canvas and saved            (the payload the page posts);
 *   B  loaded from A on a fresh page and saved  (compared with A);
 *   C  A loaded, edited (one parameter, one node moved, one brick added) and
 *      saved again                              (compared with A plus the edits).
 *
 * With WF_RT_SESSIONS ({"label": "<session id>", ...}) the loaded plan A is also
 * run twice from the page's Run button on each session, and the streams are
 * kept so that a script can compare the steps' headline statistics.
 *
 * With WF_RT_OUT (a directory) each plan's payloads and streams are written
 * there as <plan>.json. The canvas draws no edge: a drawn plan's steps have no
 * dependencies, and that is what is measured here.
 *
 *   E2E_BASE_URL=http://localhost:8080 npx playwright test e2e/workflow_builder_canvas_roundtrip.spec.ts --workers=1
 */
const LIVE = !!process.env.E2E_BASE_URL;
const BASE = process.env.E2E_BASE_URL || 'http://localhost:8080';
const API = `${BASE}/api/v1`;
const OUT = process.env.WF_RT_OUT || '';
const SESSIONS: Record<string, string> = JSON.parse(process.env.WF_RT_SESSIONS || '{}');

type Brick = { module: string; params: Record<string, string | number | boolean>; at: [number, number] };  // at: fractions of the canvas's free width and height
type Plan = { name: string; bricks: Brick[]; edit: { param: [number, string, string | number | boolean | null]; move: [number, number, number]; extra: string; extraAt: [number, number] } };
type Payload = { name: string; description: string | null; plan: any; layout: any };

// Drawn plans: modules that complete on the bundled multi-omics demo (results of
// the acceptance matrix), typed as a user would type them. Values a module does
// not register are left out by the test (the panel shows registered ones only).
const PLANS: Plan[] = [
  { name: 'diversity', bricks: [
    { module: 'data_validator', params: {}, at: [0.06, 0.10] },
    { module: 'microbiome_alpha', params: { group_column: 'Group' }, at: [0.50, 0.10] },
    { module: 'microbiome_pcoa', params: { group_column: 'Group', distance_metric: 'braycurtis' }, at: [0.06, 0.55] },
    { module: 'permanova', params: { group_column: 'Group', permutations: 199, distance_metric: 'braycurtis' }, at: [0.50, 0.55] },
  ], edit: { param: [3, 'permutations', 99], move: [1, 0.95, 0.15], extra: 'anosim', extraAt: [0.95, 0.60] } },
  { name: 'metabolome', bricks: [
    { module: 'metabolome_pca', params: { group_column: 'Group', n_components: 3 }, at: [0.08, 0.15] },
    { module: 'metabolome_alpha', params: { group_column: 'Group' }, at: [0.52, 0.15] },
    { module: 'metabolome_marker', params: { group_column: 'Group', reference_group: 'Low_bleeder' }, at: [0.08, 0.60] },
  ], edit: { param: [2, 'reference_group', 'High_bleeder'], move: [0, 0.95, 0.20], extra: 'heatmap', extraAt: [0.95, 0.65] } },
  { name: 'markers', bricks: [
    { module: 'volcano', params: { group_column: 'Group', reference_group: 'Low_bleeder', pvalue_threshold: 0.05 }, at: [0.06, 0.12] },
    { module: 'heatmap', params: { group_column: 'Group', top_n: 30 }, at: [0.50, 0.12] },
    { module: 'umap', params: { n_neighbors: 15 }, at: [0.06, 0.58] },
  ], edit: { param: [1, 'top_n', 20], move: [2, 0.95, 0.12], extra: 'tsne', extraAt: [0.95, 0.58] } },
  { name: 'coupled', bricks: [
    { module: 'cross_correlation', params: { method: 'spearman', top_n_genera: 15 }, at: [0.07, 0.12] },
    { module: 'mantel_test', params: { permutations: 199 }, at: [0.51, 0.12] },
    { module: 'procrustes', params: { n_permutations: 99 }, at: [0.07, 0.58] },
  ], edit: { param: [1, 'permutations', 99], move: [0, 0.95, 0.15], extra: 'mofa', extraAt: [0.95, 0.60] } },
  { name: 'adjusted', bricks: [
    { module: 'layer_association', params: { group_column: 'Group', n_permutations: 99 }, at: [0.06, 0.15] },
    { module: 'partial_mantel', params: { n_permutations: 99 }, at: [0.50, 0.15] },
    { module: 'adjusted_association', params: { max_features: 150 }, at: [0.06, 0.60] },
  ], edit: { param: [2, 'max_features', 100], move: [1, 0.95, 0.18], extra: 'omics_qc', extraAt: [0.95, 0.63] } },
  { name: 'taxa', bricks: [
    { module: 'rarefaction', params: { iterations: 5 }, at: [0.06, 0.10] },
    { module: 'taxonomy_bar', params: { group_column: 'Group', tax_level: 'species', top_n: 15 }, at: [0.44, 0.10] },
    { module: 'enterotype', params: { n_clusters: 3 }, at: [0.82, 0.10] },
    { module: 'dysbiosis_index', params: { group_column: 'Group', reference_group: 'Low_bleeder', case_group: 'High_bleeder' }, at: [0.06, 0.55] },
  ], edit: { param: [2, 'n_clusters', 2], move: [3, 0.95, 0.15], extra: 'dmi', extraAt: [0.95, 0.60] } },
];

async function login(username: string): Promise<string> {
  const ctx = await request.newContext({ baseURL: BASE });
  const res = await ctx.post(`${API}/auth/login`, { data: { username, password: 'Meta2b-2026' } });
  expect(res.status(), `login ${username}`).toBeLessThan(300);
  const token = (await res.json()).token as string;
  await ctx.dispose();
  return token;
}

async function registry(token: string): Promise<Record<string, any>> {
  const ctx = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { Authorization: `Bearer ${token}` } });
  const res = await ctx.get(`${API}/agent/modules`);
  expect(res.status()).toBe(200);
  const modules = (await res.json()).modules as Record<string, any>;
  await ctx.dispose();
  return modules;
}

async function openBuilder(page: Page, token: string): Promise<void> {
  await page.addInitScript((t) => {
    localStorage.setItem('token', t);
    localStorage.setItem(
      'meta2banalyst-auth',
      JSON.stringify({ state: { token: t, user: null }, version: 0 }),
    );
  }, token);
  await page.goto('/workflow-builder', { waitUntil: 'networkidle' });
  await expect(page.getByTestId('wf-canvas')).toBeVisible();
}

/** The parameters a user would type for a brick: the drawn values the module registers. */
function typed(spec: Record<string, any>, wanted: Record<string, any>): Record<string, any> {
  const out: Record<string, any> = {};
  for (const [k, v] of Object.entries(wanted)) {
    if (spec?.parameters?.[k] !== undefined) out[k] = v;
  }
  return out;
}

function valueOf(spec: Record<string, any>, key: string, v: any): any {
  const type = spec.parameters[key]?.type;
  if (type === 'int') return typeof v === 'string' ? parseInt(v, 10) : v;
  if (type === 'float') return typeof v === 'string' ? parseFloat(v) : v;
  return v;
}

async function pixels(page: Page, at: [number, number]): Promise<[number, number]> {
  const box = (await page.getByTestId('wf-canvas').boundingBox()) as { width: number; height: number };
  return [Math.round(at[0] * (box.width - 250)), Math.round(at[1] * (box.height - 120))];
}

async function draw(page: Page, reg: Record<string, any>, brick: Brick): Promise<string> {
  const at = await pixels(page, brick.at);
  const canvas = page.getByTestId('wf-canvas');
  const palette = page.locator('[draggable]', { has: page.locator('div.font-medium', { hasText: new RegExp(`^${brick.module}$`) }) }).first();
  await palette.scrollIntoViewIfNeeded();
  await palette.dragTo(canvas, { targetPosition: { x: at[0], y: at[1] } });
  const node = canvas.locator('div.absolute', { hasText: brick.module }).last();
  await expect(node).toBeVisible();
  const id = (await node.locator('span.text-\\[10px\\]').last().textContent())?.trim() as string;
  if (Object.keys(brick.params).length > 0) {
    await node.locator('p').first().click();
    const panel = page.locator('div.w-72.border-l');
    await expect(panel.locator('h3')).toHaveText(brick.module);
    for (const key of Object.keys(typed(reg[brick.module], brick.params))) {
      const field = panel.locator('label', { hasText: new RegExp(`^${key}$`) }).locator('xpath=following-sibling::*[1]');
      const type = reg[brick.module].parameters[key].type;
      const v = brick.params[key];
      if (type === 'enum') await field.selectOption(String(v));
      else if (type === 'bool') await (v ? field.check() : field.uncheck());
      else await field.fill(String(v));
    }
  }
  return id;
}

async function moveNode(page: Page, module: string, nth: number, to: [number, number]): Promise<void> {
  const canvas = page.getByTestId('wf-canvas');
  const box = (await canvas.boundingBox()) as { x: number; y: number };
  const node = canvas.locator('div.absolute', { hasText: module }).nth(nth);
  const nb = (await node.boundingBox()) as { x: number; y: number; width: number; height: number };
  await page.mouse.move(nb.x + nb.width / 2, nb.y + nb.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + to[0] + 4, box.y + to[1] + 4, { steps: 6 });
  await page.mouse.move(box.x + to[0], box.y + to[1], { steps: 2 });
  await page.mouse.up();
}

async function saveFromCanvas(page: Page, name: string): Promise<{ payload: Payload; id: string }> {
  const toolbarSave = page.getByRole('button', { name: /^save$/i });
  await expect(toolbarSave).toBeEnabled();
  await toolbarSave.click();
  await page.getByTestId('wf-save-name').fill(name);
  const posted = page.waitForRequest((r) => r.url().endsWith('/api/v1/workflows') && r.method() === 'POST');
  const responded = page.waitForResponse((r) => r.url().endsWith('/api/v1/workflows') && r.request().method() === 'POST');
  await page.getByRole('dialog').getByRole('button', { name: /^save$/i }).click();
  const payload = (await posted).postDataJSON() as Payload;
  const res = await responded;
  expect(res.status()).toBe(200);
  await expect(page.getByRole('dialog')).toBeHidden();
  return { payload, id: ((await res.json()) as { id: string }).id };
}

async function loadOnCanvas(page: Page, name: string): Promise<void> {
  await page.getByTestId('wf-load').click();
  await page.getByRole('option', { name: new RegExp(`^${name}`) }).click();
  await expect(page.getByTestId('wf-canvas').locator('div.absolute').first()).toBeVisible();
}

async function runFromCanvas(page: Page, sessionId: string): Promise<string> {
  await page.getByPlaceholder('or paste a Session ID').fill(sessionId);
  const started = page.waitForResponse((r) => r.url().includes('/agent/execute') && r.request().method() === 'POST', { timeout: 600_000 });
  const clicked = page.getByRole('button', { name: /run workflow/i });
  await expect(clicked).toBeEnabled({ timeout: 600_000 });
  await clicked.click();
  return (await started).text();
}

function sse(text: string): Array<Record<string, any>> {
  const events: Array<Record<string, any>> = [];
  for (const line of text.split('\n')) {
    if (!line.startsWith('data: ')) continue;
    try {
      events.push(JSON.parse(line.slice(6)));
    } catch {
      // a frame the page's own reader would also skip
    }
  }
  return events;
}

const stable = (v: any) => JSON.stringify(v);

test.describe('Workflow Builder: the canvas\'s own round trip (live stack)', () => {
  test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
  test.use({ actionTimeout: 60_000 });  // a control the page does not show fails the test instead of waiting it out
  test.describe.configure({ mode: 'serial' });

  let owner: string;
  let reg: Record<string, any>;
  test.beforeAll(async () => {
    owner = await login('student01');
    reg = await registry(owner);
  });

  for (const plan of PLANS) {
    test(`a drawn plan is the same plan after the page's own save and load: ${plan.name}`, async ({ browser }) => {
      test.setTimeout(900_000);
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const pageErrors: string[] = [];
      page.on('pageerror', (e) => pageErrors.push(e.message.slice(0, 200)));
      const stamp = `e2e-rt-${plan.name}-${Date.now()}`;
      const record: Record<string, any> = { plan: plan.name, stamp, drawn: plan.bricks };

      // A: drawn and saved.
      await openBuilder(page, owner);
      const ids: string[] = [];
      for (const b of plan.bricks) ids.push(await draw(page, reg, b));
      record.ids = ids;
      const a = await saveFromCanvas(page, `${stamp}-a`);
      record.A = a;

      // B: loaded on a fresh page and saved again.
      const fresh = await browser.newContext();
      const pageB = await fresh.newPage();
      pageB.on('pageerror', (e) => pageErrors.push(e.message.slice(0, 200)));
      await openBuilder(pageB, owner);
      await loadOnCanvas(pageB, `${stamp}-a`);
      const b = await saveFromCanvas(pageB, `${stamp}-b`);
      record.B = b;
      record.identity = {
        plan_equal: stable(a.payload.plan) === stable(b.payload.plan),
        layout_equal: stable(a.payload.layout) === stable(b.payload.layout),
      };
      expect(record.identity.plan_equal, 'the plan after the round trip').toBe(true);
      expect(record.identity.layout_equal, 'the layout after the round trip').toBe(true);
      const storeCtx = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { Authorization: `Bearer ${owner}` } });
      const stored = await storeCtx.get(`${API}/workflows/${a.id}`);
      const storedBody = await stored.json();
      await storeCtx.dispose();
      record.stored_equals_posted = stable(storedBody.plan) === stable(a.payload.plan) && stable(storedBody.layout) === stable(a.payload.layout);
      expect(record.stored_equals_posted, 'what the server keeps is what the page posted').toBe(true);

      // C: loaded, edited and saved again: the edit is carried and nothing else changes.
      const [idx, key, value] = plan.edit.param;
      const target = pageB.getByTestId('wf-canvas').locator('div.absolute', { hasText: plan.bricks[idx].module }).last();
      await target.locator('p').first().click();
      const panel = pageB.locator('div.w-72.border-l');
      const field = panel.locator('label', { hasText: new RegExp(`^${key}$`) }).locator('xpath=following-sibling::*[1]');
      const registered = reg[plan.bricks[idx].module].parameters?.[key];
      if (registered && value !== null) {
        if (registered.type === 'enum') await field.selectOption(String(value));
        else if (registered.type === 'bool') await field.click();
        else await field.fill(String(value));
      }
      const moveTo = await pixels(pageB, [plan.edit.move[1], plan.edit.move[2]]);
      await moveNode(pageB, plan.bricks[plan.edit.move[0]].module, 0, moveTo);
      const extraId = await draw(pageB, reg, { module: plan.edit.extra, params: {}, at: plan.edit.extraAt });
      const extraAt = await pixels(pageB, plan.edit.extraAt);
      const c = await saveFromCanvas(pageB, `${stamp}-c`);
      record.C = c;
      const expected = JSON.parse(stable(a.payload.plan));
      if (registered && value !== null) expected.steps[idx].params[key] = valueOf(reg[plan.bricks[idx].module], key, value);
      const maxN = Math.max(...ids.map((i) => parseInt(i.replace('step_', ''), 10)));
      expected.steps.push({ id: extraId, module: plan.edit.extra, params: {}, depends_on: [], description: reg[plan.edit.extra].description });
      expected.estimated_time = `${Math.max(1, expected.steps.length * 2)} minutes`;
      const expectedLayout = JSON.parse(stable(a.payload.layout));
      const moved = expectedLayout.find((l: any) => l.id === ids[plan.edit.move[0]]);
      [moved.x, moved.y] = moveTo;
      expectedLayout.push({ id: extraId, x: extraAt[0], y: extraAt[1] });
      expect(extraId).toBe(`step_${maxN + 1}`);
      record.edit = { expected_plan_equals: stable(expected) === stable(c.payload.plan), expected_layout_equals: stable(expectedLayout) === stable(c.payload.layout) };
      expect(record.edit.expected_plan_equals, 'the edited plan is the first plan plus the edit').toBe(true);
      expect(record.edit.expected_layout_equals, 'the edited layout is the first layout plus the edit').toBe(true);
      expect(pageErrors).toEqual([]);

      // Runs: the loaded plan A, twice per session, from the page's Run button.
      record.runs = {};
      for (const [label, sid] of Object.entries(SESSIONS)) {
        const streams: string[] = [];
        for (let i = 0; i < 2; i++) {
          const runCtx = await browser.newContext();
          const runPage = await runCtx.newPage();
          runPage.on('pageerror', (e) => pageErrors.push(e.message.slice(0, 200)));
          await openBuilder(runPage, owner);
          await loadOnCanvas(runPage, `${stamp}-a`);
          const text = await runFromCanvas(runPage, sid);
          streams.push(text);
          record.runs[`${label}:${i + 1}`] = sse(text);
          await runCtx.close();
        }
        record.runs[`${label}:same_stream`] = streams[0] === streams[1];
      }

      if (OUT) {
        mkdirSync(OUT, { recursive: true });
        writeFileSync(path.join(OUT, `${plan.name}.json`), JSON.stringify(record, null, 1));
      }
      for (const p of [ctx, fresh]) await p.close();

      // Clean up what this run created.
      const api = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { Authorization: `Bearer ${owner}` } });
      try {
        const rows = (await (await api.get(`${API}/workflows`)).json()) as Array<{ id: string; name: string }>;
        for (const row of rows.filter((r) => r.name.startsWith(stamp))) await api.delete(`${API}/workflows/${row.id}`);
      } finally {
        await api.dispose();
      }
    });
  }
});
