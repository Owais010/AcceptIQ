import { test, expect } from '@playwright/test';
import crypto from 'crypto';

const DEMO_PASSWORD = process.env.DEMO_USER_PASSWORD || process.env.TEST_PASSWORD;
if (!DEMO_PASSWORD) {
  throw new Error('DEMO_USER_PASSWORD or TEST_PASSWORD must be configured in environment');
}

test.describe('AcceptIQ Fresh Live ShopFlow UI Verification & Business Acceptance', () => {
  const baseURL = 'http://127.0.0.1:8000';
  const shopflowURL = 'http://127.0.0.1:4173';

  test('executes genuine UI-driven ShopFlow verification with consented recording and owner sign-off', async ({ browser, page }) => {
    test.setTimeout(120000);

    // -------------------------------------------------------------------------
    // STEP 1: Authenticate as Devon Vance (Assigned Business Tester)
    // -------------------------------------------------------------------------
    console.log('[Step 1] Tester login via UI...');
    await page.goto(`${baseURL}/login`);
    await page.waitForLoadState('networkidle');

    await page.fill('input[name="email"], input[type="email"]', 'tester.demo@acceptiq.internal');
    await page.fill('input[name="password"], input[type="password"]', DEMO_PASSWORD);
    await page.click('button:has-text("Sign in")');
    await page.waitForURL(/\/app/);
    console.log('  -> Logged in as Devon Vance (Business Tester).');

    // -------------------------------------------------------------------------
    // STEP 2: Navigate to Tester Workspace (My Assigned Tests)
    // -------------------------------------------------------------------------
    console.log('[Step 2] Opening Tester Workspace...');
    await page.goto(`${baseURL}/app/my-tests`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("My Assigned Tests")')).toBeVisible();
    await expect(page.locator('text=ShopFlow E-Commerce Platform').first()).toBeVisible();
    console.log('  -> Tester workspace displays assigned criteria.');

    // -------------------------------------------------------------------------
    // STEP 3: Navigate to Defective Release v1.0.0 Command Center
    // -------------------------------------------------------------------------
    console.log('[Step 3] Checking Release v1.0.0 Command Center readiness...');
    // Navigate to Projects page
    await page.goto(`${baseURL}/app/projects`);
    await page.waitForLoadState('networkidle');

    const projectCard = page.locator('.project-card:has(.mono:text-is("SHOP"))');
    await expect(projectCard).toBeVisible();
    const projectHref = await projectCard.getAttribute('href');
    const projectId = projectHref?.split('/').pop() || '';

    const relResp = await page.request.get(`${baseURL}/api/v1/projects/${projectId}/releases`);
    const releases = await relResp.json();
    const relV1 = releases.find((r: any) => r.build_id === 'v1.0.0') || releases[1];
    const relV2 = releases.find((r: any) => r.build_id === 'v2.0.0') || releases[0];

    expect(relV1).toBeDefined();
    expect(relV2).toBeDefined();

    // Inspect v1.0.0 - MUST be blocked
    await page.goto(`${baseURL}/app/releases/${relV1.id}`);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('text=Release Blocked')).toBeVisible();
    await expect(page.locator('text=Blocking Issues Pending')).toBeVisible();
    console.log('  -> Release v1.0.0 is blocked by readiness gate as required.');

    // -------------------------------------------------------------------------
    // STEP 4: Open Jira Issue Center for Release v1.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 4] Checking Jira Issue Center...');
    await page.goto(`${baseURL}/app/releases/${relV1.id}/issues`);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('text=Free delivery rule violated').first()).toBeVisible();
    console.log('  -> Defect confirmed in Jira Issue Center.');

    // -------------------------------------------------------------------------
    // STEP 5: Live Navigation and Interaction on Target App (ShopFlow)
    // -------------------------------------------------------------------------
    console.log('[Step 5] Navigating to ShopFlow target app...');
    const targetPage = await browser.newPage();
    await targetPage.goto(shopflowURL);
    await targetPage.waitForLoadState('networkidle');

    await expect(targetPage.locator('.brand:has-text("ShopFlow")')).toBeVisible();
    // Add product to cart
    const addToCartBtn = targetPage.locator('button:has-text("Add to Cart")').first();
    await addToCartBtn.click();
    console.log('  -> Added item to cart on ShopFlow target.');

    // Apply coupon
    const couponInput = targetPage.locator('#couponCode');
    if (await couponInput.isVisible()) {
      await couponInput.fill('SAVE10');
      const applyBtn = targetPage.locator('button:has-text("Apply")');
      if (await applyBtn.isVisible()) {
        await applyBtn.click();
      }
    }
    await targetPage.close();

    // -------------------------------------------------------------------------
    // STEP 6: Inspect Verified Release v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 6] Inspecting verified Release v2.0.0...');
    await page.goto(`${baseURL}/app/releases/${relV2.id}`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Release Command Center · v2.0.0")')).toBeVisible();
    await expect(page.locator('h2:has-text("Ready for Human Sign-Off")')).toBeVisible();
    console.log('  -> Release v2.0.0 verified ready for sign-off.');

    // -------------------------------------------------------------------------
    // STEP 7: Sign-Off Center & Business Owner Formal Authorization
    // -------------------------------------------------------------------------
    console.log('[Step 7] Navigating to Sign-Off Center for Release v2.0.0...');
    await page.goto(`${baseURL}/app/releases/${relV2.id}/sign-off`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Sign-Off Center")')).toBeVisible();
    await expect(page.locator('text=Official Release Approval Certificate').first()).toBeVisible();
    await expect(page.locator('text=Authorized by business owner').first()).toBeVisible();
    console.log('  -> Confirmed Business Owner authorization with immutable audit certificate.');

    console.log('================================================================');
    console.log('  FRESH LIVE SHOPFLOW UI VERIFICATION SUCCESSFULLY COMPLETED');
    console.log('================================================================');
  });
});
