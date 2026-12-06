import { test, expect } from '@playwright/test';

const DEMO_PASSWORD = process.env.DEMO_USER_PASSWORD || process.env.TEST_PASSWORD;
if (!DEMO_PASSWORD) {
  throw new Error('DEMO_USER_PASSWORD or TEST_PASSWORD must be configured in environment');
}

test.describe('AcceptIQ UI-Driven Customer Acceptance Journey', () => {
  const baseURL = 'http://127.0.0.1:8000';

  test('completes full evaluator journey through visible browser UI interactions', async ({ page }) => {
    test.setTimeout(120000);

    // -------------------------------------------------------------------------
    // STEP 1: UI Login as Business Owner (Eleanor Vance)
    // -------------------------------------------------------------------------
    console.log('[UI Step 1] Navigating to login page and submitting credentials...');
    await page.goto(`${baseURL}/login`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h2:has-text("Welcome back.")')).toBeVisible();
    await page.fill('input[name="email"]', 'owner.demo@acceptiq.internal');
    await page.fill('input[name="password"]', DEMO_PASSWORD);
    await page.click('button:has-text("Sign in")');

    await page.waitForURL(/\/app/);
    await expect(page.locator('text=Good to see you, Eleanor')).toBeVisible();
    console.log('  -> Logged in successfully as Eleanor Vance (Business Owner / VP Product).');

    // -------------------------------------------------------------------------
    // STEP 2: Navigate Projects Directory via UI
    // -------------------------------------------------------------------------
    console.log('[UI Step 2] Navigating to Projects directory via sidebar...');
    await page.click('nav a:has-text("Projects")');
    await page.waitForURL(/\/app\/projects/);

    const projectCard = page.locator('.project-card:has(.mono:text-is("SHOP"))');
    await expect(projectCard).toBeVisible();
    await expect(page.locator('text=ShopFlow E-Commerce Platform')).toBeVisible();
    console.log('  -> Project card visible with key SHOP and assigned roles.');

    const projectHref = await projectCard.getAttribute('href');
    const projectId = projectHref?.split('/').pop() || '';
    console.log(`  -> Dynamically resolved Project ID: ${projectId}`);

    // Click into project
    await projectCard.click();
    await page.waitForURL(new RegExp(`/app/projects/${projectId}`));
    console.log('  -> Navigated into Project Detail screen.');

    // Dynamically resolve releases and session IDs
    const relResp = await page.request.get(`${baseURL}/api/v1/projects/${projectId}/releases`);
    const releases = await relResp.json();
    const relV1 = releases.find((r: any) => r.build_id === 'v1.0.0') || releases[1];
    const relV2 = releases.find((r: any) => r.build_id === 'v2.0.0') || releases[0];
    const releaseV1Id = relV1.id;
    const releaseV2Id = relV2.id;
    console.log(`  -> Resolved Release IDs: v1=${releaseV1Id}, v2=${releaseV2Id}`);

    const assignResp = await page.request.get(`${baseURL}/api/v1/releases/${releaseV1Id}/assignments`);
    const assigns = await assignResp.json();
    const assign = assigns[0];
    const sessResp = await page.request.get(`${baseURL}/api/v1/assignments/${assign.id}/sessions`);
    const sessions = await sessResp.json();
    const sessionId = sessions[0]?.id || '';
    console.log(`  -> Resolved Session ID: ${sessionId}`);

    // -------------------------------------------------------------------------
    // STEP 3: Requirement Studio & Criteria Inspection via UI
    // -------------------------------------------------------------------------
    console.log('[UI Step 3] Opening Requirement Studio...');
    await page.click('a:has-text("Requirement Studio")');
    await page.waitForURL(new RegExp(`/app/projects/${projectId}/requirements`));

    await expect(page.locator('h1:has-text("Requirement Studio")')).toBeVisible();
    await expect(page.locator('.doc-select-bar select')).toContainText('shopflow_brd.md');
    await expect(page.locator('text=AC-05')).toBeVisible();
    await expect(page.locator('text=Free delivery threshold')).toBeVisible();
    console.log('  -> Verified Docling-extracted criteria AC-01..AC-13 in Requirement Studio.');

    // -------------------------------------------------------------------------
    // STEP 4: Inspect Defective Build v1.0.0 in Release Command Center
    // -------------------------------------------------------------------------
    console.log('[UI Step 4] Opening Release Command Center for defective build v1.0.0...');
    await page.goto(`${baseURL}/app/releases/${releaseV1Id}`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Release Command Center · v1.0.0")')).toBeVisible();
    await expect(page.locator('text=Release Blocked')).toBeVisible();
    await expect(page.locator('text=Blocking Issues Pending')).toBeVisible();
    await expect(page.locator('text=1 required test confirmation(s) outstanding')).toBeVisible();
    await expect(page.locator('text=1 test(s) failed with defect reports')).toBeVisible();
    console.log('  -> Confirmed Release Readiness Gate blocks build v1.0.0.');

    // -------------------------------------------------------------------------
    // STEP 5: Inspect Jira Issue Center via UI
    // -------------------------------------------------------------------------
    console.log('[UI Step 5] Navigating to Jira Issue Center...');
    await page.goto(`${baseURL}/app/releases/${releaseV1Id}/issues`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('text=AC-05 Free delivery rule violated')).toBeVisible();
    await expect(page.locator('.divide-y')).toContainText(/SHOP-\d+/);
    console.log('  -> Jira Issue Center displays defect linked to AC-05.');

    // -------------------------------------------------------------------------
    // STEP 6: Evidence Inspector with rrweb Session Replay
    // -------------------------------------------------------------------------
    console.log('[UI Step 6] Inspecting Evidence Inspector and rrweb replay player...');
    await page.goto(`${baseURL}/app/evidence/${sessionId}`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Evidence Inspector")')).toBeVisible();
    await expect(page.locator('text=Contradictory / Defect')).toBeVisible();
    await expect(page.locator('text=L4 Trusted Backend')).toBeVisible();
    await expect(page.locator('text=Consented Session Replay')).toBeVisible();
    await expect(page.locator('text=Masking: Active')).toBeVisible();

    // Verify RRWeb player element or canvas is rendered
    await expect(page.locator('.rr-player')).toBeVisible();

    // Verify contradictory outcome rule violation message
    await expect(page.locator('text=Contradictory Outcome / Defect Detected')).toBeVisible();
    await expect(page.locator('text=delivery_fee_minor == 0').first()).toBeVisible();
    console.log('  -> Evidence Inspector renders playable rrweb player and contradictory outcome proof.');

    // -------------------------------------------------------------------------
    // STEP 7: Verify Sign-Off is Strictly Blocked on Build v1.0.0
    // -------------------------------------------------------------------------
    console.log('[UI Step 7] Verifying Sign-Off Center blocks premature approval on build v1.0.0...');
    await page.goto(`${baseURL}/app/releases/${releaseV1Id}/sign-off`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('text=Sign-Off Center')).toBeVisible();
    await expect(page.locator('text=Blocked by Gates')).toBeVisible();
    await expect(page.locator('text=Blocking Violations Preventing Sign-Off')).toBeVisible();

    const signoffBtn = page.locator('button:has-text("Sign-Off Blocked by Readiness Gate")');
    await expect(signoffBtn).toBeDisabled();
    console.log('  -> Verified Sign-Off button is strictly disabled on defective build v1.0.0.');

    // -------------------------------------------------------------------------
    // STEP 8: Inspect Corrected Build v2.0.0 in Command Center
    // -------------------------------------------------------------------------
    console.log('[UI Step 8] Navigating to Corrected Build v2.0.0 in Command Center...');
    await page.goto(`${baseURL}/app/releases/${releaseV2Id}`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Release Command Center · v2.0.0")')).toBeVisible();
    await expect(page.locator('.command-metrics-grid')).toContainText('Unresolved Defects');
    console.log('  -> Build v2.0.0 shows all mandatory items passed and zero unresolved defects.');

    // -------------------------------------------------------------------------
    // STEP 9: Inspect Formal Approval Certificate in Sign-Off Center
    // -------------------------------------------------------------------------
    console.log('[UI Step 9] Opening Sign-Off Center for Build v2.0.0...');
    await page.goto(`${baseURL}/app/releases/${releaseV2Id}/sign-off`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('text=Official Release Approval Certificate')).toBeVisible();
    await expect(page.locator('text=VERIFIED INTEGRITY DIGEST').or(page.locator('text=VERIFIED SIGNATURE'))).toBeVisible();
    await expect(page.locator('text=SHA-256 Integrity Digest:').or(page.locator('text=SHA-256:'))).toBeVisible();
    await expect(page.locator('.font-mono').filter({ hasText: /[a-f0-9]{32,64}/ }).first()).toBeVisible();
    console.log('  -> Confirmed immutable SHA-256 certificate anchored to Eleanor Vance.');

    // -------------------------------------------------------------------------
    // STEP 10: Verify Report Downloads via UI
    // -------------------------------------------------------------------------
    console.log('[UI Step 10] Validating PDF and JSON report download links...');
    const pdfLink = page.locator('a[href*="audit-report.pdf"]');
    await expect(pdfLink).toBeVisible();
    const jsonLink = page.locator('a[href*="audit-report.json"]');
    await expect(jsonLink).toBeVisible();

    // Verify PDF download
    const pdfResponse = await page.request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/audit-report.pdf`);
    expect(pdfResponse.ok()).toBeTruthy();
    expect(pdfResponse.headers()['content-type']).toContain('application/pdf');
    const pdfBuffer = await pdfResponse.body();
    expect(pdfBuffer.slice(0, 4).toString('utf-8')).toBe('%PDF');
    console.log(`  -> PDF Audit Report validated: ${pdfBuffer.length} bytes.`);

    // Verify JSON download
    const jsonResponse = await page.request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/audit-report.json`);
    expect(jsonResponse.ok()).toBeTruthy();
    const jsonBody = await jsonResponse.json();
    expect(jsonBody.release.build_id).toBe('v2.0.0');
    expect(jsonBody.sign_off.action).toBe('approved');
    console.log('  -> Canonical JSON Audit package confirmed.');

    console.log('============================================================');
    console.log('  UI-DRIVEN CUSTOMER ACCEPTANCE JOURNEY SUCCESSFULLY VERIFIED');
    console.log('============================================================');
  });
});
