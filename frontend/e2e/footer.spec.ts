import { test, expect } from '@playwright/test';

// Delivery-design §3: the running release must be visible in the UI so users
// can quote the exact version when reporting issues.
test.describe('Footer version display', () => {
  test('footer shows backend version and repo link', async ({ page }) => {
    await page.goto('/');
    const footer = page.getByTestId('app-footer');
    await expect(footer).toBeVisible();
    // Version is fetched from /health; allow time for the request to resolve.
    await expect(footer).toContainText(/Meta2bAnalyst\s+v\d+\.\d+\.\d+/, {
      timeout: 10000,
    });
    await expect(
      footer.getByRole('link', { name: 'HuangShiLab/Meta2bAnalyst' })
    ).toBeVisible();
  });
});
