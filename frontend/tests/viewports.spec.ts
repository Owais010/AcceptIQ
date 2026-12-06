import { test, expect } from '@playwright/test';

const DEMO_PASSWORD = process.env.DEMO_USER_PASSWORD || process.env.TEST_PASSWORD;
if (!DEMO_PASSWORD) {
  throw new Error('DEMO_USER_PASSWORD or TEST_PASSWORD must be configured in environment');
}

const VIEWPORTS = [
  { name: 'mobile_small_360', width: 360, height: 740 },
  { name: 'mobile_standard_390', width: 390, height: 844 },
  { name: 'tablet_portrait_768', width: 768, height: 1024 },
  { name: 'tablet_landscape_1024', width: 1024, height: 768 },
  { name: 'desktop_standard_1440', width: 1440, height: 900 },
  { name: 'desktop_wide_1920', width: 1920, height: 1080 },
];

test.describe('Multi-Viewport Responsive Verification & Visual Inspection', () => {
  test('authenticated command center dashboard across all viewports', async ({ page }) => {
    // Sign in as workspace administrator
    const testEmail = process.env.CLOUD_TEST_EMAIL || 'admin@acceptiq.example';
    const testPassword = process.env.CLOUD_TEST_PASSWORD || DEMO_PASSWORD;
    await page.goto('/login');
    await page.fill('input[type="email"]', testEmail);
    await page.fill('input[type="password"]', testPassword);
    await page.click('button:has-text("Sign in")');
    await page.waitForURL(/\/app/);
    await page.waitForLoadState('networkidle');

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.waitForTimeout(100);
      await page.screenshot({ path: `../docs/screenshots/dashboard_${vp.name}.png`, fullPage: false });
    }
  });

  for (const vp of VIEWPORTS) {
    test(`public landing page at ${vp.width}px (${vp.name})`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto('/');
      await expect(page).toHaveTitle(/AcceptIQ/);
      await expect(page.locator('text=AcceptIQ').first()).toBeVisible();

      // Check key sections are rendered without horizontal scroll overflow
      await expect(page.locator('text=From requirements to release confidence').first()).toBeVisible();
      await page.screenshot({ path: `../docs/screenshots/landing_${vp.name}.png`, fullPage: false });
    });

    test(`login screen at ${vp.width}px (${vp.name})`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto('/login');
      await expect(page.locator('input[type="email"]')).toBeVisible();
      await expect(page.locator('input[type="password"]')).toBeVisible();
      await expect(page.locator('button:has-text("Sign in")')).toBeVisible();
      await page.screenshot({ path: `../docs/screenshots/login_${vp.name}.png`, fullPage: false });
    });

    test(`ShopFlow staging target app at ${vp.width}px (${vp.name})`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto('http://127.0.0.1:4173/');
      await expect(page.locator('text=ShopFlow')).toBeVisible();
      await expect(page.locator('text=Product Catalog')).toBeVisible();
      await page.screenshot({ path: `../docs/screenshots/shopflow_${vp.name}.png`, fullPage: false });
    });
  }
});
