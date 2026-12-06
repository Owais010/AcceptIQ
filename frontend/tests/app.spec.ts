import { test, expect } from '@playwright/test';

test.describe('AcceptIQ Public Experience & Responsiveness', () => {
  test('homepage renders brand and core messaging', async ({ page }) => {
    await page.goto('/');
    await expect(page).toHaveTitle(/AcceptIQ/);
    await expect(page.locator('text=AcceptIQ').first()).toBeVisible();
    await expect(page.locator('text=From requirements to release confidence').first()).toBeVisible();
  });

  test('public pages navigate cleanly', async ({ page }) => {
    await page.goto('/product');
    await expect(page.locator('text=Product').first()).toBeVisible();

    await page.goto('/how-it-works');
    await expect(page.locator('text=How It Works').first()).toBeVisible();

    await page.goto('/security');
    await expect(page.locator('text=Security').first()).toBeVisible();

    await page.goto('/privacy');
    await expect(page.locator('text=Privacy').first()).toBeVisible();
  });

  test('login screen displays secure authentication form', async ({ page }) => {
    await page.goto('/login');
    await expect(page.locator('input[type="email"]')).toBeVisible();
    await expect(page.locator('input[type="password"]')).toBeVisible();
    await expect(page.locator('button:has-text("Sign in")')).toBeVisible();
  });

  test('responsive layout at mobile resolution (390x844)', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    await expect(page.locator('text=AcceptIQ').first()).toBeVisible();
    // Screenshot for visual record
    await page.screenshot({ path: '../fixtures/screenshot_mobile_390.png' });
  });

  test('responsive layout at desktop resolution (1440x900)', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/');
    await expect(page.locator('text=AcceptIQ').first()).toBeVisible();
    // Screenshot for visual record
    await page.screenshot({ path: '../fixtures/screenshot_desktop_1440.png' });
  });
});
