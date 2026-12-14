import { test, expect } from '@playwright/test';
import type { Page } from '@playwright/test';

const LIVE = !!process.env.E2E_BASE_URL;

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
    await page.getByRole('button', { name: /Upload & Use/i }).click();
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    // listed twice once the upload is done: under Current Session and in the Data Ready card
    await expect(page.getByText('qiime_feature_table.biom', { exact: true }).first()).toBeVisible();
    await expect(page.getByText(/Session ID/i)).toBeVisible();
  });

  test('should proceed to inspection after upload (live stack)', async ({ page }) => {
    test.skip(!LIVE, 'needs the live backend: set E2E_BASE_URL=http://localhost:8080');
    await login(page);
    await page.goto('/upload');
    await stagePipelineExamples(page, '2bRAD-M', ['2brad_m_species.csv', 'metadata_gut.csv', '2brad_m_function.csv']);
    await page.getByRole('button', { name: /Upload & Use/i }).click();
    await expect(page.getByText('Data Ready', { exact: true })).toBeVisible({ timeout: 60000 });
    await page.getByRole('link', { name: /Data Inspection/i }).click();
    await expect(page).toHaveURL(/.*\/inspect/);
  });
});
