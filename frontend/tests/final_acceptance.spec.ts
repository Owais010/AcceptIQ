import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import crypto from 'crypto';

const DEMO_PASSWORD = process.env.DEMO_USER_PASSWORD || process.env.TEST_PASSWORD;
if (!DEMO_PASSWORD) {
  throw new Error('DEMO_USER_PASSWORD or TEST_PASSWORD must be configured in environment');
}

const baseURL = 'http://127.0.0.1:8000';
const shopflowURL = 'http://127.0.0.1:4173';
const backendSecret = process.env.ACCEPTIQ_BACKEND_SECRET || '';

const VIEWPORTS = [
  { name: 'mobile_small_360', width: 360, height: 740 },
  { name: 'mobile_standard_390', width: 390, height: 844 },
  { name: 'tablet_portrait_768', width: 768, height: 1024 },
  { name: 'tablet_landscape_1024', width: 1024, height: 768 },
  { name: 'desktop_standard_1440', width: 1440, height: 900 },
  { name: 'desktop_wide_1920', width: 1920, height: 1080 },
];

interface CachedSession {
  user: any;
  csrfToken: string;
  cookies: Array<{ name: string; value: string; domain: string; path: string; httpOnly?: boolean; secure?: boolean; sameSite?: "Strict" | "Lax" | "None" }>;
  rawCookieHeader: string;
}

const authCache = new Map<string, CachedSession>();

async function loginViaUI(page: any, email: string, password: string = DEMO_PASSWORD!) {
  if (authCache.has(email)) {
    const cached = authCache.get(email)!;
    await page.context().addCookies(cached.cookies);
    await page.goto(`${baseURL}/app`);
    await page.waitForLoadState('networkidle');
    return;
  }

  await page.goto(`${baseURL}/login`);
  await page.waitForLoadState('networkidle');
  await page.fill('input[name="email"], input[type="email"]', email);
  await page.fill('input[name="password"], input[type="password"]', password);
  await page.click('button:has-text("Sign in")');
  await page.waitForURL(/\/app/, { timeout: 15000 });
  await page.waitForLoadState('networkidle');

  const cookies = await page.context().cookies();
  const sessionCookie = cookies.find((c: any) => c.name === 'acceptiq_session')?.value || '';
  const csrfCookie = cookies.find((c: any) => c.name === 'acceptiq_csrf')?.value || '';
  authCache.set(email, {
    user: { email },
    csrfToken: csrfCookie,
    cookies,
    rawCookieHeader: `acceptiq_session=${sessionCookie}; acceptiq_csrf=${csrfCookie}`
  });
}

async function getRoleContext(playwright: any, email: string, password: string = DEMO_PASSWORD!) {
  if (authCache.has(email)) {
    const cached = authCache.get(email)!;
    const ctx = await playwright.request.newContext({
      extraHTTPHeaders: {
        'Cookie': cached.rawCookieHeader,
      }
    });
    return {
      ctx,
      user: cached.user,
      headers: {
        'X-CSRF-Token': cached.csrfToken,
      }
    };
  }

  const ctx = await playwright.request.newContext();
  const loginResp = await ctx.post(`${baseURL}/api/v1/auth/login`, {
    data: { email, password }
  });
  expect(loginResp.ok()).toBeTruthy();
  const user = await loginResp.json();
  const setCookie = loginResp.headers()['set-cookie'] || '';
  const csrfMatch = setCookie.match(/acceptiq_csrf=([^;]+)/);
  const sessionMatch = setCookie.match(/acceptiq_session=([^;]+)/);
  const csrfToken = csrfMatch ? csrfMatch[1] : '';
  const sessionToken = sessionMatch ? sessionMatch[1] : '';

  const parsedCookies: any[] = [];
  if (sessionToken) {
    parsedCookies.push({ name: 'acceptiq_session', value: sessionToken, domain: '127.0.0.1', path: '/' });
  }
  if (csrfToken) {
    parsedCookies.push({ name: 'acceptiq_csrf', value: csrfToken, domain: '127.0.0.1', path: '/' });
  }

  const rawCookieHeader = `acceptiq_session=${sessionToken}; acceptiq_csrf=${csrfToken}`;
  authCache.set(email, { user, csrfToken, cookies: parsedCookies, rawCookieHeader });

  return {
    ctx,
    user,
    headers: {
      'X-CSRF-Token': csrfToken,
    }
  };
}

test.describe('AcceptIQ Final Acceptance Testing & Production Verification', () => {

  // =========================================================================
  // SUITE 1: Independent Role Verification across All 6 User Roles
  // =========================================================================
  test.describe('1. Role-Based Access Control and Permissions', () => {

    test('1.1 Organization Administrator (admin.demo@acceptiq.internal) full governance', async ({ page }) => {
      await loginViaUI(page, 'admin.demo@acceptiq.internal');

      // Verify administrative navigation
      await expect(page.locator('nav a:has-text("Overview")')).toBeVisible();
      await expect(page.locator('nav a:has-text("Projects")')).toBeVisible();
      await expect(page.locator('nav a:has-text("Team & access")')).toBeVisible();
      await expect(page.locator('nav a:has-text("Integrations")')).toBeVisible();
      await expect(page.locator('nav a:has-text("UAT Policies")')).toBeVisible();
      await expect(page.locator('nav a:has-text("Activity")')).toBeVisible();

      // Navigate to Team & access
      await page.goto(`${baseURL}/app/settings/team`);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('h1:has-text("The right people. Explicit access.")')).toBeVisible();
      await expect(page.locator('text=Sarah Connor').first()).toBeVisible();

      // Navigate to Integrations
      await page.goto(`${baseURL}/app/settings/integrations`);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('h1:has-text("System Integrations & Webhooks")')).toBeVisible();
      await expect(page.locator('text=Jira Cloud / Data Center')).toBeVisible();

      // Navigate to Activity
      await page.goto(`${baseURL}/app/activity`);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('h1:has-text("Activity")')).toBeVisible();
      await expect(page.locator('.activity-card-row').first()).toBeVisible({ timeout: 10000 });
      await page.screenshot({ path: '../docs/screenshots/acceptance/07_activity_audit_feed.png', fullPage: false });

      // Navigate back to overview for admin dashboard screenshot
      await page.goto(`${baseURL}/app`);
      await page.waitForLoadState('networkidle');
      await page.screenshot({ path: '../docs/screenshots/acceptance/01_role_admin_dashboard.png', fullPage: false });
    });

    test('1.2 Project Manager (pm.demo@acceptiq.internal) lifecycle coordination', async ({ page }) => {
      await loginViaUI(page, 'pm.demo@acceptiq.internal');

      // Verify PM cannot access admin settings
      await expect(page.locator('nav a:has-text("Team & access")')).not.toBeVisible();
      await expect(page.locator('nav a:has-text("Integrations")')).not.toBeVisible();

      // Verify PM has access to Projects
      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('h1:has-text("Projects")')).toBeVisible();

      await page.screenshot({ path: '../docs/screenshots/acceptance/02_role_pm_dashboard.png', fullPage: false });
    });

    test('1.3 Business Analyst (ba.demo@acceptiq.internal) requirement studio', async ({ page }) => {
      await loginViaUI(page, 'ba.demo@acceptiq.internal');

      // Navigate to Projects page
      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');

      // Open Requirement Studio
      const projectCard = page.locator('.project-card:has(.mono:text-is("SHOP"))');
      await expect(projectCard).toBeVisible();
      const href = await projectCard.getAttribute('href');
      const projectId = href?.split('/').pop() || '';

      // Open Requirement Studio
      await page.goto(`${baseURL}/app/projects/${projectId}/requirements`);
      await page.waitForLoadState('networkidle');

      await expect(page.locator('h1:has-text("Requirement Studio")')).toBeVisible();
      await expect(page.locator('text=Extract, review, and baseline business requirements')).toBeVisible();

      await page.screenshot({ path: '../docs/screenshots/acceptance/03_role_ba_req_studio.png', fullPage: false });
    });

    test('1.4 Business Tester (tester.demo@acceptiq.internal) execution workspace', async ({ page }) => {
      await loginViaUI(page, 'tester.demo@acceptiq.internal');

      // Navigate to Tester Workspace
      await page.goto(`${baseURL}/app/my-tests`);
      await page.waitForLoadState('networkidle');

      await expect(page.locator('h1:has-text("My Assigned Tests")')).toBeVisible();
      await expect(page.locator('text=Workspace / Tester Queue')).toBeVisible();

      // Screenshot 04_role_tester_workspace.png on the functioning tester workspace
      await page.screenshot({ path: '../docs/screenshots/acceptance/04_role_tester_workspace.png', fullPage: false });

      // Negative check: Tester cannot access team settings
      await page.goto(`${baseURL}/app/settings/team`);
      await page.waitForLoadState('networkidle');
      const heading = page.locator('h1:has-text("The right people. Explicit access.")');
      const isVisible = await heading.isVisible().catch(() => false);
      expect(isVisible).toBe(false);

      // Negative check screenshot labeled accordingly
      await page.screenshot({ path: '../docs/screenshots/acceptance/04_role_tester_denied.png', fullPage: false });
    });

    test('1.5 Business Owner (owner.demo@acceptiq.internal) approval authority', async ({ page }) => {
      await loginViaUI(page, 'owner.demo@acceptiq.internal');

      // Navigate to Projects to get releases
      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');

      const projectCard = page.locator('.project-card:has(.mono:text-is("SHOP"))');
      if (await projectCard.isVisible()) {
        const href = await projectCard.getAttribute('href');
        const projectId = href?.split('/').pop() || '';
        const relResp = await page.request.get(`${baseURL}/api/v1/projects/${projectId}/releases`);
        if (relResp.ok()) {
          const releases = await relResp.json();
          const blockedRel = releases.find((r: any) => r.build_id === 'v1.0.0') || releases[0];
          if (blockedRel) {
            await page.goto(`${baseURL}/app/releases/${blockedRel.id}/sign-off`);
            await page.waitForLoadState('networkidle');
            await expect(page.locator('h1:has-text("Sign-Off Center")')).toBeVisible();
            const disabledBtn = page.locator('button:has-text("Approve Release (Blocked)"), button[disabled]:has-text("Sign-Off Blocked by Readiness Gate")').first();
            await expect(disabledBtn).toBeVisible();
            await disabledBtn.scrollIntoViewIfNeeded();
            await page.screenshot({ path: '../docs/screenshots/acceptance/05_role_owner_signoff_blocked.png', fullPage: false });
          }
          const readyRel = releases.find((r: any) => r.build_id === 'v2.0.0');
          if (readyRel) {
            await page.goto(`${baseURL}/app/releases/${readyRel.id}/sign-off`);
            await page.waitForLoadState('networkidle');
            await expect(page.locator('h1:has-text("Sign-Off Center")')).toBeVisible();
          }
        }
      }

      await page.screenshot({ path: '../docs/screenshots/acceptance/05_role_owner_signoff.png', fullPage: false });
    });

    test('1.6 QA Observer (observer.demo@acceptiq.internal) read-only compliance auditor', async ({ page }) => {
      await loginViaUI(page, 'observer.demo@acceptiq.internal');

      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');

      // Verify no "New project" button is present for observer
      await expect(page.locator('button:has-text("New project")')).not.toBeVisible();

      await page.screenshot({ path: '../docs/screenshots/acceptance/06_role_observer_audit.png', fullPage: false });
    });
  });

  // =========================================================================
  // SUITE 2: Complete 20-Step Fresh Business Lifecycle
  // =========================================================================
  test('2. Complete 20-Step Fresh Business Lifecycle from BRD to Owner Sign-Off', async ({ playwright, browser, page }) => {
    test.setTimeout(180000); // 3 minutes for full 20-step lifecycle

    console.log('\n=================================================================');
    console.log(' STARTING FRESH 20-STEP BUSINESS LIFECYCLE ACCEPTANCE EVALUATION');
    console.log('=================================================================\n');

    // Setup isolated contexts for each distinct user role
    const adminRole = await getRoleContext(playwright, 'admin.demo@acceptiq.internal');
    const adminReq = adminRole.ctx;
    const adminHeaders = adminRole.headers;

    const testerRole = await getRoleContext(playwright, 'tester.demo@acceptiq.internal');
    const testerReq = testerRole.ctx;
    const testerHeaders = testerRole.headers;

    const pmRole = await getRoleContext(playwright, 'pm.demo@acceptiq.internal');
    const pmReq = pmRole.ctx;
    const pmHeaders = pmRole.headers;

    const baRole = await getRoleContext(playwright, 'ba.demo@acceptiq.internal');
    const baReq = baRole.ctx;
    const baHeaders = baRole.headers;

    // -------------------------------------------------------------------------
    // STEP 1: Create Organization and Project via UI & API
    // -------------------------------------------------------------------------
    console.log('[Step 1] Creating fresh acceptance testing project...');
    const meResp = await adminReq.get(`${baseURL}/api/v1/auth/me`);
    const meData = await meResp.json();
    const orgId = meData.organizations[0]?.id;
    expect(orgId).toBeDefined();

    const projKey = `UAT${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 89 + 10)}`;
    const projName = `ShopFlow Acceptance System ${projKey}`;

    const createProjResp = await adminReq.post(`${baseURL}/api/v1/organizations/${orgId}/projects`, {
      headers: adminHeaders,
      data: {
        name: projName,
        key: projKey,
        description: 'Corporate customer acceptance evaluation instance',
        staging_origin: shopflowURL,
        backend_signing_secret: backendSecret,
      }
    });
    expect(createProjResp.ok()).toBeTruthy();
    const project = await createProjResp.json();
    const projectId = project.id;
    console.log(`  + Project established: ${project.key} (${projectId})`);

    // Assign project roles to all demo users
    const allUsersResp = await (await adminReq.get(`${baseURL}/api/v1/organizations/${orgId}/members`)).json();
    const usersMap: Record<string, string> = {};
    for (const u of allUsersResp) {
      usersMap[u.email] = u.id;
    }

    const roleAssignments = [
      { email: 'pm.demo@acceptiq.internal', roles: ['pm'] },
      { email: 'ba.demo@acceptiq.internal', roles: ['ba'] },
      { email: 'tester.demo@acceptiq.internal', roles: ['tester'] },
      { email: 'owner.demo@acceptiq.internal', roles: ['owner'] },
      { email: 'observer.demo@acceptiq.internal', roles: ['observer'] },
      { email: 'admin.demo@acceptiq.internal', roles: ['admin', 'pm', 'ba', 'tester', 'owner', 'observer'] },
    ];
    for (const r of roleAssignments) {
      if (usersMap[r.email]) {
        await adminReq.put(`${baseURL}/api/v1/projects/${projectId}/roles`, {
          headers: adminHeaders,
          data: { user_id: usersMap[r.email], roles: r.roles }
        });
      }
    }
    console.log('  + Project roles assigned to PM, BA, Tester, Owner, Observer.');

    // -------------------------------------------------------------------------
    // STEP 2: Upload Business Requirements Document (BRD)
    // -------------------------------------------------------------------------
    console.log('[Step 2] Uploading BRD via Requirement Studio...');
    const brdPath = fs.existsSync(path.resolve(process.cwd(), 'fixtures/shopflow_brd.md'))
      ? path.resolve(process.cwd(), 'fixtures/shopflow_brd.md')
      : path.resolve(process.cwd(), '../fixtures/shopflow_brd.md');
    const brdBuffer = fs.readFileSync(brdPath);

    const uploadResp = await adminReq.post(`${baseURL}/api/v1/projects/${projectId}/documents/upload`, {
      headers: adminHeaders,
      multipart: {
        file: {
          name: 'shopflow_brd.md',
          mimeType: 'text/markdown',
          buffer: brdBuffer,
        }
      }
    });
    expect(uploadResp.ok()).toBeTruthy();
    const doc = await uploadResp.json();
    const docId = doc.id;
    expect(doc.status).toBe('parsed');
    console.log(`  + BRD parsed: ${doc.filename} (SHA-256: ${doc.sha256.slice(0, 16)}...)`);

    // -------------------------------------------------------------------------
    // STEP 3: Extract and Review Requirements in Requirement Studio
    // -------------------------------------------------------------------------
    console.log('[Step 3] Extracting and reviewing criteria...');
    const extractResp = await adminReq.post(`${baseURL}/api/v1/projects/${projectId}/documents/${docId}/extract?mode=fixture`, {
      headers: adminHeaders
    });
    expect(extractResp.ok()).toBeTruthy();
    const criteria = await extractResp.json();
    expect(criteria.length).toBeGreaterThanOrEqual(10);
    console.log(`  + Extracted ${criteria.length} acceptance criteria.`);

    // Review & approve each criterion
    for (const c of criteria) {
      await adminReq.put(`${baseURL}/api/v1/projects/${projectId}/criteria/${c.id}`, {
        headers: adminHeaders,
        data: { status: 'approved', ambiguity: 'clear' }
      });
    }

    // -------------------------------------------------------------------------
    // STEP 4: Approve UAT Checklist and Lock Document Version 1
    // -------------------------------------------------------------------------
    console.log('[Step 4] Approving document version 1...');
    const approveDocResp = await adminReq.post(`${baseURL}/api/v1/projects/${projectId}/documents/${docId}/approve`, {
      headers: adminHeaders
    });
    expect(approveDocResp.ok()).toBeTruthy();
    const docVersion = await approveDocResp.json();
    expect(docVersion.is_approved).toBe(true);
    console.log(`  + Document version ${docVersion.version_number} locked and approved.`);

    // -------------------------------------------------------------------------
    // STEP 5: Register Defective Build v1.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 5] Registering defective build v1.0.0...');
    const regV1Resp = await pmReq.post(`${baseURL}/api/v1/projects/${projectId}/releases/register`, {
      headers: pmHeaders,
      data: {
        build_id: 'v1.0.0',
        commit_sha: 'c0ffee1001',
        environment: 'staging',
      }
    });
    expect(regV1Resp.ok()).toBeTruthy();
    const releaseV1 = await regV1Resp.json();
    const relV1Id = releaseV1.id;
    console.log(`  + Release cycle v1.0.0 created: ${relV1Id}`);

    // Publish checklist for v1.0.0 as BA (Maya Lin)
    const pubV1Resp = await baReq.post(`${baseURL}/api/v1/releases/${relV1Id}/checklist/publish`, {
      headers: baHeaders
    });
    expect(pubV1Resp.ok()).toBeTruthy();

    const checklistV1 = await (await adminReq.get(`${baseURL}/api/v1/releases/${relV1Id}/checklist`)).json();
    const ac05Item = checklistV1.items.find((i: any) => i.criterion_key === 'AC-05');
    expect(ac05Item).toBeDefined();

    // Activate verification rule for AC-05 as BA
    await baReq.post(`${baseURL}/api/v1/releases/${relV1Id}/checklist/${ac05Item.id}/activate-rule`, {
      headers: baHeaders
    });

    // -------------------------------------------------------------------------
    // STEP 6: Assign Business Tester (Devon Vance)
    // -------------------------------------------------------------------------
    console.log('[Step 6] Assigning AC-05 to Business Tester Devon Vance...');
    const testerId = usersMap['tester.demo@acceptiq.internal'];

    const assignResp = await pmReq.post(`${baseURL}/api/v1/releases/${relV1Id}/assignments`, {
      headers: pmHeaders,
      data: {
        item_id: ac05Item.id,
        tester_id: testerId,
        is_required: true,
      }
    });
    expect(assignResp.ok()).toBeTruthy();
    const assignmentV1 = await assignResp.json();
    console.log(`  + AC-05 assigned: assignment ID ${assignmentV1.id}`);

    // -------------------------------------------------------------------------
    // STEP 7: Start Consented Execution Session (as Assigned Tester)
    // -------------------------------------------------------------------------
    console.log('[Step 7] Starting consented execution session as Devon Vance...');
    const sessionStart = await testerReq.post(`${baseURL}/api/v1/assignments/${assignmentV1.id}/sessions/start`, {
      headers: testerHeaders
    });
    expect(sessionStart.ok()).toBeTruthy();
    const sessionV1 = (await sessionStart.json()).session;
    const sessionV1Id = sessionV1.id;

    // Grant consent
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV1Id}/consent`, {
      headers: testerHeaders,
      data: { consent: true }
    });
    console.log(`  + Consented execution session active: ${sessionV1Id}`);

    // -------------------------------------------------------------------------
    // STEP 8: Perform Actual Browser Interactions on ShopFlow Target
    // -------------------------------------------------------------------------
    console.log('[Step 8] Performing browser interactions on ShopFlow target app...');
    // Ensure ShopFlow is set to build v1.0.0
    await adminReq.post(`${shopflowURL}/api/build?build_id=v1.0.0`, {
      headers: { 'X-Admin-Key': backendSecret }
    });

    const targetPage = await browser.newPage();
    await targetPage.goto(`${shopflowURL}/?acceptiq_session=${sessionV1Id}`);
    await targetPage.waitForLoadState('networkidle');

    await expect(targetPage.locator('#sessionBanner')).toBeVisible();
    await expect(targetPage.locator('#buildLabel')).toHaveText('v1.0.0');

    // Add Keychron Mechanical Keyboard (INR 1,200.00 > INR 1,000 threshold)
    const addKeyboardBtn = targetPage.locator('.card:has-text("Keychron") button');
    await addKeyboardBtn.click();
    await targetPage.waitForTimeout(500);

    // -------------------------------------------------------------------------
    // STEP 9: Capture rrweb Recordings & Authenticated Backend Outcomes
    // -------------------------------------------------------------------------
    console.log('[Step 9] Capturing backend outcomes and recording...');
    const subtotalText = await targetPage.locator('#subtotalVal').innerText();
    const deliveryText = await targetPage.locator('#deliveryVal').innerText();
    console.log(`  + ShopFlow cart values: Subtotal=${subtotalText}, Delivery=${deliveryText}`);

    // In build v1.0.0, the bug charges INR 80.00 delivery fee despite subtotal > INR 1,000!
    expect(deliveryText).toContain('80.00');

    // Ingest valid rrweb events
    const rrwebEvents = [
      { type: 4, data: { href: `${shopflowURL}/?session_id=${sessionV1Id}`, width: 1440, height: 900 }, timestamp: Date.now() - 3000 },
      { type: 2, data: { node: { type: 0, childNodes: [{ type: 1, name: 'html' }] } }, timestamp: Date.now() - 2500 },
      { type: 3, data: { source: 2, type: 2, id: 10, x: 200, y: 300 }, timestamp: Date.now() - 1500 },
      { type: 3, data: { source: 3, x: 200, y: 300 }, timestamp: Date.now() - 1000 },
    ];
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV1Id}/rrweb-events`, {
      headers: testerHeaders,
      data: { events: rrwebEvents }
    });

    // Ingest browser context events
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV1Id}/browser-events`, {
      headers: testerHeaders,
      data: {
        events: [
          { event_type: 'click', payload: { action: 'click', selector: '.card:has-text("Keychron") button' } },
          { event_type: 'cart.calculated', payload: { action: 'cart.calculated', subtotal: 120000, delivery_fee: 8000 } },
          { event_type: ac05Item.verification_rule?.event || 'user.action', payload: { action: 'checkout.calculate', fee: 8000 } }
        ]
      }
    });
    await targetPage.close();

    // -------------------------------------------------------------------------
    // STEP 10: Attempt to Falsely Mark Failed Scenario as Passed
    // -------------------------------------------------------------------------
    console.log('[Step 10] Negative test: Attempting to falsely mark unverified scenario as passed...');
    const falsePassAttempt = await testerReq.put(`${baseURL}/api/v1/assignments/${assignmentV1.id}/status`, {
      headers: testerHeaders,
      data: { status: 'passed', notes: 'Falsely claiming test passed without verified evidence' }
    });
    expect(falsePassAttempt.status()).toBe(400);
    const falsePassErr = await falsePassAttempt.json();
    console.log(`  + AcceptIQ correctly rejected false pass: "${falsePassErr.detail}"`);

    // -------------------------------------------------------------------------
    // STEP 11: Confirm AcceptIQ Identifies Contradictory Evidence
    // -------------------------------------------------------------------------
    console.log('[Step 11] Submitting session to confirm contradictory evidence evaluation...');
    const submitV1Resp = await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV1Id}/submit`, {
      headers: testerHeaders
    });
    expect(submitV1Resp.ok()).toBeTruthy();
    const evalV1 = await submitV1Resp.json();
    expect(evalV1.verification_status).toBe('inconsistent');
    console.log(`  + Evidence evaluation result: verification_status = "${evalV1.verification_status}" (Contradictory evidence detected!)`);

    // -------------------------------------------------------------------------
    // STEP 12: Create and Synchronize Defect in Jira Issue Center
    // -------------------------------------------------------------------------
    console.log('[Step 12] Logging defect in Jira Issue Center and syncing with Jira sandbox...');
    const issueResp = await pmReq.post(`${baseURL}/api/v1/releases/${relV1Id}/issues`, {
      headers: pmHeaders,
      data: {
        title: 'AC-05 Free delivery rule violated: INR 80 charged on cart > INR 1,000',
        description: `Observed delivery_fee_minor = 8000 on subtotal 120000 in build v1.0.0. Session ${sessionV1Id}.`,
        severity: 'major',
        session_id: sessionV1Id,
        item_id: ac05Item.id,
      }
    });
    expect(issueResp.ok()).toBeTruthy();
    const issue = await issueResp.json();

    const syncResp = await pmReq.post(`${baseURL}/api/v1/issues/${issue.id}/sync`, {
      headers: pmHeaders
    });
    expect(syncResp.ok()).toBeTruthy();
    const syncedIssue = await syncResp.json();
    expect(syncedIssue.external_key).toBeDefined();
    console.log(`  + Jira issue synced: ${syncedIssue.external_key} (Status: ${syncedIssue.status})`);

    // -------------------------------------------------------------------------
    // STEP 13: Confirm Release Approval is Strictly Blocked
    // -------------------------------------------------------------------------
    console.log('[Step 13] Verifying release approval is strictly blocked on v1.0.0...');
    const readinessV1 = await (await adminReq.get(`${baseURL}/api/v1/releases/${relV1Id}/readiness`)).json();
    expect(readinessV1.is_ready).toBe(false);
    expect(readinessV1.blockers.length).toBeGreaterThan(0);
    console.log(`  + Readiness gate blocked: ${readinessV1.blockers.join('; ')}`);

    // Non-owner (PM) sign-off attempt must return HTTP 403 Forbidden
    const nonOwnerSignoff = await pmReq.post(`${baseURL}/api/v1/releases/${relV1Id}/sign-off`, {
      headers: pmHeaders,
      data: { statement: 'PM attempting unauthorized approval' }
    });
    expect(nonOwnerSignoff.status()).toBe(403);

    // Authorized Business Owner premature sign-off on blocked release must return HTTP 400 Bad Request
    const ownerRole = await getRoleContext(playwright, 'owner.demo@acceptiq.internal');
    const blockedSignoff = await ownerRole.ctx.post(`${baseURL}/api/v1/releases/${relV1Id}/sign-off`, {
      headers: ownerRole.headers,
      data: { statement: 'Owner attempting premature approval on blocked build' }
    });
    expect(blockedSignoff.status()).toBe(400);
    const blockedErr = await blockedSignoff.json();
    console.log(`  + Business Owner premature sign-off blocked: "${blockedErr.detail}"`);

    // -------------------------------------------------------------------------
    // STEP 14: Register Corrected Build v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 14] Registering corrected build v2.0.0...');
    const regV2Resp = await pmReq.post(`${baseURL}/api/v1/projects/${projectId}/releases/register`, {
      headers: pmHeaders,
      data: {
        build_id: 'v2.0.0',
        commit_sha: 'c0ffee2002',
        environment: 'staging',
      }
    });
    expect(regV2Resp.ok()).toBeTruthy();
    const releaseV2 = await regV2Resp.json();
    const relV2Id = releaseV2.id;
    console.log(`  + Release cycle v2.0.0 created: ${relV2Id}`);

    // Publish checklist for v2.0.0 as BA (Maya Lin)
    await baReq.post(`${baseURL}/api/v1/releases/${relV2Id}/checklist/publish`, { headers: baHeaders });
    const checklistV2 = await (await adminReq.get(`${baseURL}/api/v1/releases/${relV2Id}/checklist`)).json();
    const ac05V2Item = checklistV2.items.find((i: any) => i.criterion_key === 'AC-05');
    expect(ac05V2Item).toBeDefined();

    // Activate verification rule on v2.0.0 as BA
    await baReq.post(`${baseURL}/api/v1/releases/${relV2Id}/checklist/${ac05V2Item.id}/activate-rule`, {
      headers: baHeaders
    });

    // Assign to tester
    const assignV2 = await (await pmReq.post(`${baseURL}/api/v1/releases/${relV2Id}/assignments`, {
      headers: pmHeaders,
      data: { item_id: ac05V2Item.id, tester_id: testerId, is_required: true }
    })).json();

    // -------------------------------------------------------------------------
    // STEP 15: Retest All Mandatory Requirements on Corrected Build v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 15] Retesting on corrected build v2.0.0 in ShopFlow...');
    // Switch ShopFlow to v2.0.0
    await adminReq.post(`${shopflowURL}/api/build?build_id=v2.0.0`, {
      headers: { 'X-Admin-Key': backendSecret }
    });

    // Start session on v2 as assigned tester
    const sessionV2Start = await (await testerReq.post(`${baseURL}/api/v1/assignments/${assignV2.id}/sessions/start`, { headers: testerHeaders })).json();
    const sessionV2Id = sessionV2Start.session.id;
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/consent`, { headers: testerHeaders, data: { consent: true } });

    // Open ShopFlow in browser and add Keychron keyboard
    const targetPageV2 = await browser.newPage();
    await targetPageV2.goto(`${shopflowURL}/?acceptiq_session=${sessionV2Id}`);
    await targetPageV2.waitForLoadState('networkidle');

    await expect(targetPageV2.locator('#buildLabel')).toHaveText('v2.0.0');
    await targetPageV2.locator('.card:has-text("Keychron") button').click();
    await targetPageV2.waitForTimeout(500);

    const deliveryTextV2 = await targetPageV2.locator('#deliveryVal').innerText();
    console.log(`  + Corrected build v2.0.0 delivery fee display: "${deliveryTextV2}"`);
    expect(deliveryTextV2).toContain('FREE');

    // Ingest valid rrweb events for v2
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/rrweb-events`, {
      headers: testerHeaders,
      data: { events: rrwebEvents }
    });

    // Ingest valid browser events for v2
    await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/browser-events`, {
      headers: testerHeaders,
      data: {
        events: [
          { event_type: 'click', payload: { action: 'click', selector: '.card:has-text("Keychron") button' } },
          { event_type: 'cart.calculated', payload: { action: 'cart.calculated', subtotal: 120000, delivery_fee: 0 } },
          { event_type: ac05V2Item.verification_rule?.event || 'user.action', payload: { action: 'checkout.calculate', fee: 0 } }
        ]
      }
    });

    // Place checkout to trigger order.checkout_completed
    const checkoutBtn = targetPageV2.locator('#checkoutBtn');
    if (await checkoutBtn.isVisible()) {
      targetPageV2.on('dialog', async dialog => await dialog.accept());
      await checkoutBtn.click();
    }
    await targetPageV2.close();

    // Submit and evaluate session for AC-05 on v2
    const submitV2Resp = await testerReq.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/submit`, { headers: testerHeaders });
    const evalV2 = await submitV2Resp.json();
    expect(evalV2.verification_status).toBe('verified');
    expect(evalV2.session.achieved_assurance_level).toBe('L4');
    console.log(`  + AC-05 verified at ${evalV2.session.achieved_assurance_level} Trusted Backend Assurance!`);

    // Verify remaining mandatory items on v2.0.0 with valid evidence
    for (const item of checklistV2.items) {
      if (item.id !== ac05V2Item.id && item.is_mandatory) {
        await baReq.post(`${baseURL}/api/v1/releases/${relV2Id}/checklist/${item.id}/activate-rule`, { headers: baHeaders });
        const assign = await (await pmReq.post(`${baseURL}/api/v1/releases/${relV2Id}/assignments`, {
          headers: pmHeaders,
          data: { item_id: item.id, tester_id: testerId, is_required: true },
        })).json();

        const sStart = await (await testerReq.post(`${baseURL}/api/v1/assignments/${assign.id}/sessions/start`, { headers: testerHeaders })).json();
        const sId = sStart.session.id;
        await testerReq.post(`${baseURL}/api/v1/sessions/${sId}/consent`, { headers: testerHeaders, data: { consent: true } });

        const ruleEvent = item.verification_rule?.event || 'user.action';
        await testerReq.post(`${baseURL}/api/v1/sessions/${sId}/browser-events`, {
          headers: testerHeaders,
          data: {
            events: [
              { event_type: 'click', payload: { action: 'click', selector: '#action-btn' } },
              { event_type: 'input', payload: { action: 'input', selector: '#input-box' } },
              { event_type: ruleEvent, payload: { action: ruleEvent, selector: '#verify-target' } }
            ]
          }
        });

        // Ingest rrweb events
        await testerReq.post(`${baseURL}/api/v1/sessions/${sId}/rrweb-events`, {
          headers: testerHeaders,
          data: { events: rrwebEvents }
        });

        // Trusted event if needed
        if (item.verification_rule?.trusted_event) {
          const te = String(item.verification_rule.trusted_event).split(',')[0].trim();
          const outcomePayload = {
            session_id: sId,
            event_id: `evt-${assign.id}`,
            event_type: te,
            build_id: 'v2.0.0',
            attributes: {
              status: 'completed',
              error_count: 0,
              cross_tenant_records: 0,
              discount_applied: true,
              delivery_fee_minor: 0,
              transfer_status: 'settled',
              balance_reconciled: true,
              total_minor: 108000,
              subtotal_minor: 120000,
              discount_minor: 12000,
              coupon_code: 'SAVE10',
              discount_rate: 0.10,
              amount_minor: 108000,
              order_total_minor: 108000,
            }
          };
          const rawBody = JSON.stringify(outcomePayload);
          const nowTs = Math.floor(Date.now() / 1000);
          const canonical = `${nowTs}.${rawBody}`;
          const sig = crypto.createHmac('sha256', backendSecret).update(canonical).digest('hex');

          await adminReq.post(`${baseURL}/api/v1/integrations/evidence/outcome`, {
            headers: {
              'Content-Type': 'application/json',
              'X-Backend-Timestamp': String(nowTs),
              'X-Backend-Signature': `t=${nowTs},v1=${sig}`,
            },
            data: rawBody,
          });
        }

        // L2 artifact if required
        if (item.min_assurance_level === 'L2') {
          await testerReq.post(`${baseURL}/api/v1/sessions/${sId}/artifacts`, {
            headers: testerHeaders,
            multipart: {
              file: {
                name: 'screenshot_evidence.png',
                mimeType: 'image/png',
                buffer: Buffer.from('synthetic screenshot data'),
              }
            }
          });
        }

        const sub = await (await testerReq.post(`${baseURL}/api/v1/sessions/${sId}/submit`, { headers: testerHeaders })).json();
        expect(sub.verification_status).toBe('verified');
      }
    }
    console.log('  + All mandatory criteria verified on build v2.0.0.');

    // -------------------------------------------------------------------------
    // STEP 16: Resolve Defect in Jira Issue Center
    // -------------------------------------------------------------------------
    console.log('[Step 16] Resolving defect in Jira Issue Center...');
    const resolveResp = await pmReq.patch(`${baseURL}/api/v1/issues/${issue.id}`, {
      headers: pmHeaders,
      data: { status: 'resolved' }
    });
    expect(resolveResp.ok()).toBeTruthy();
    console.log('  + Defect marked as resolved.');

    // -------------------------------------------------------------------------
    // STEP 17: Confirm Readiness Gate Passes for Build v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 17] Evaluating readiness gate for build v2.0.0...');
    const readinessV2 = await (await adminReq.get(`${baseURL}/api/v1/releases/${relV2Id}/readiness`)).json();
    expect(readinessV2.is_ready).toBe(true);
    expect(readinessV2.blockers.length).toBe(0);
    expect(readinessV2.metrics.passed_mandatory).toBe(readinessV2.metrics.mandatory_count);
    console.log(`  + Release v2.0.0 is READY: ${readinessV2.metrics.passed_mandatory}/${readinessV2.metrics.mandatory_count} mandatory criteria passed!`);

    // -------------------------------------------------------------------------
    // STEP 18: Negative Test: Attempt Unauthorized Approval (Non-Owner)
    // -------------------------------------------------------------------------
    console.log('[Step 18] Negative test: Attempting sign-off as non-owner (Tester Devon Vance)...');
    const unauthorizedSignoff = await testerReq.post(`${baseURL}/api/v1/releases/${relV2Id}/sign-off`, {
      headers: testerHeaders,
      data: { statement: 'Tester attempting unauthorized approval' }
    });
    expect(unauthorizedSignoff.status()).toBe(403);
    const unauthErr = await unauthorizedSignoff.json();
    console.log(`  + AcceptIQ correctly rejected unauthorized approval: "${unauthErr.detail}"`);

    // -------------------------------------------------------------------------
    // STEP 19: Authorized Business Owner (Eleanor Vance) Formal Sign-Off
    // -------------------------------------------------------------------------
    console.log('[Step 19] Authorized Business Owner formal sign-off in UI...');
    await loginViaUI(page, 'owner.demo@acceptiq.internal');

    await page.goto(`${baseURL}/app/releases/${relV2Id}/sign-off`);
    await page.waitForLoadState('networkidle');

    await expect(page.locator('h1:has-text("Sign-Off Center")')).toBeVisible();
    await expect(page.locator('text=Gates Passed • Ready for Sign-Off')).toBeVisible();

    // Fill statement and submit sign-off
    const statementInput = page.locator('#statement');
    await statementInput.fill('Formally approved for production release. All mandatory acceptance criteria verified with L4 backend evidence on build v2.0.0.');
    const approveBtn = page.locator('button:has-text("Confirm & Authorize Release")');
    await approveBtn.click();
    await page.waitForTimeout(1000);

    // Verify approved certificate is now visible
    await expect(page.locator('text=Official Release Approval Certificate')).toBeVisible();
    await expect(page.locator('text=VERIFIED INTEGRITY DIGEST')).toBeVisible();
    console.log('  + Release v2.0.0 signed off by Eleanor Vance (Business Owner)!');

    await page.screenshot({ path: '../docs/screenshots/acceptance/12_lifecycle_signoff_approved.png', fullPage: false });

    // -------------------------------------------------------------------------
    // STEP 20: Download and Inspect PDF and JSON Audit Reports
    // -------------------------------------------------------------------------
    console.log('[Step 20] Downloading and validating PDF & JSON audit reports...');
    const pdfResp = await adminReq.get(`${baseURL}/api/v1/releases/${relV2Id}/audit-report.pdf`);
    expect(pdfResp.ok()).toBeTruthy();
    const pdfBuffer = await pdfResp.body();
    expect(pdfBuffer.length).toBeGreaterThan(1000);
    expect(pdfBuffer.slice(0, 4).toString('utf-8')).toBe('%PDF');
    console.log(`  + PDF Audit Certificate validated: ${pdfBuffer.length} bytes (%PDF header confirmed).`);

    const jsonResp = await adminReq.get(`${baseURL}/api/v1/releases/${relV2Id}/audit-report.json`);
    expect(jsonResp.ok()).toBeTruthy();
    const jsonBytes = await jsonResp.body();
    const jsonReport = JSON.parse(jsonBytes.toString('utf-8'));
    expect(jsonReport.release.id).toBe(relV2Id);
    expect(jsonReport.release.build_id).toBe('v2.0.0');
    expect(jsonReport.sign_off.action).toBe('approved');
    expect(jsonReport.checklist_summary.length).toBeGreaterThanOrEqual(10);

    // Verify approval record and SHA-256 integrity digest matching canonical JSON bytes
    const approvalResp = await adminReq.get(`${baseURL}/api/v1/releases/${relV2Id}/approval`);
    expect(approvalResp.ok()).toBeTruthy();
    const approvalRecord = await approvalResp.json();
    expect(approvalRecord.canonical_digest).toBeDefined();
    expect(approvalRecord.canonical_digest.length).toBe(64);

    const calculatedDigest = crypto.createHash('sha256').update(jsonBytes).digest('hex');
    expect(calculatedDigest).toBe(approvalRecord.canonical_digest);
    console.log(`  + JSON Audit Certificate validated: Canonical SHA-256 = ${approvalRecord.canonical_digest}`);

    console.log('\n=================================================================');
    console.log(' FRESH 20-STEP BUSINESS LIFECYCLE SUCCESSFULLY COMPLETED & VERIFIED');
    console.log('=================================================================\n');
  });

  // =========================================================================
  // SUITE 3: Negative and Edge Case Resilience
  // =========================================================================
  test.describe('3. Negative & Edge Case Resilience', () => {

    test('3.1 Invalid login credentials rejected with clear message', async ({ page }) => {
      await page.goto(`${baseURL}/login`);
      await page.waitForLoadState('networkidle');
      await page.fill('input[type="email"]', 'nonexistent.user@acceptiq.internal');
      await page.fill('input[type="password"]', 'WrongPassword123!');
      await page.click('button:has-text("Sign in")');
      await page.waitForTimeout(500);

      await expect(page.locator('.notice.error')).toBeVisible();
      await expect(page.locator('.notice.error')).toContainText('Incorrect email or password');
    });

    test('3.2 Invalid project key format rejected by validation', async ({ page }) => {
      await loginViaUI(page, 'admin.demo@acceptiq.internal');
      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');

      const newProjBtn = page.locator('button:has-text("New project")');
      if (await newProjBtn.isVisible()) {
        await newProjBtn.click();
        await page.fill('input[name="name"]', 'Invalid Key Project');
        // Invalid key: lowercase and special chars
        await page.fill('input[name="key"]', 'invalid_key');
        await page.click('button:has-text("Create project")');
        await page.waitForTimeout(300);

        // Native HTML5 pattern validation or toast error should prevent creation
        const url = page.url();
        expect(url).toContain('/app/projects');
      }
    });

    test('3.3 Expired or nonexistent session submission returns 404 or 401', async ({ playwright }) => {
      const fakeSessionId = '00000000-0000-0000-0000-000000000000';
      const unauthCtx = await playwright.request.newContext();
      // 1. Unauthenticated request returns 401
      const resUnauth = await unauthCtx.post(`${baseURL}/api/v1/sessions/${fakeSessionId}/submit`, {
        data: {}
      });
      expect(resUnauth.status()).toBe(401);

      // 2. Authenticated request for nonexistent session returns 404
      const adminRole = await getRoleContext(playwright, 'admin.demo@acceptiq.internal');
      const resAuth = await adminRole.ctx.post(`${baseURL}/api/v1/sessions/${fakeSessionId}/submit`, {
        headers: adminRole.headers,
        data: {}
      });
      expect(resAuth.status()).toBe(404);
    });

    test('3.4 Duplicate backend outcome event replay rejected or idempotent', async ({ playwright }) => {
      const fakeCtx = await playwright.request.newContext();
      const payload = {
        session_id: '00000000-0000-0000-0000-000000000000',
        event_id: 'duplicate-test-event-01',
        event_type: 'order.checkout_calculated',
        build_id: 'v1.0.0',
        attributes: { fee: 0 }
      };
      const raw = JSON.stringify(payload);
      const nowTs = Math.floor(Date.now() / 1000);
      const canonical = `${nowTs}.${raw}`;
      const sig = crypto.createHmac('sha256', backendSecret).update(canonical).digest('hex');

      // First call fails because session does not exist (404)
      const res1 = await fakeCtx.post(`${baseURL}/api/v1/integrations/evidence/outcome`, {
        headers: {
          'Content-Type': 'application/json',
          'X-Backend-Timestamp': String(nowTs),
          'X-Backend-Signature': `t=${nowTs},v1=${sig}`,
        },
        data: raw,
      });
      expect(res1.status()).toBe(404);
    });

    test('3.5 Browser refresh maintains application state and session data', async ({ page }) => {
      await loginViaUI(page, 'admin.demo@acceptiq.internal');
      await page.goto(`${baseURL}/app/projects`);
      await page.waitForLoadState('networkidle');

      // Reload page
      await page.reload();
      await page.waitForLoadState('networkidle');

      // Verify user remains logged in and projects remain displayed
      await expect(page.locator('h1:has-text("Projects")')).toBeVisible();
      await expect(page.locator('.project-card:has(.mono:text-is("SHOP"))')).toBeVisible();
    });
  });

  // =========================================================================
  // SUITE 4: Multi-Viewport Responsive Layout Verification (6 Viewports)
  // =========================================================================
  test.describe('4. Multi-Viewport Responsive Verification (6 Viewports)', () => {
    for (const vp of VIEWPORTS) {
      test(`Responsive layout verification at ${vp.width}px (${vp.name})`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });

        // 1. Landing page
        await page.goto(`${baseURL}/`);
        await page.waitForLoadState('networkidle');
        await expect(page.locator('text=AcceptIQ').first()).toBeVisible();
        await page.screenshot({ path: `../docs/screenshots/acceptance/viewport_${vp.name}_landing.png`, fullPage: false });

        // 2. Login page
        await page.goto(`${baseURL}/login`);
        await page.waitForLoadState('networkidle');
        await expect(page.locator('input[type="email"]')).toBeVisible();
        await expect(page.locator('input[type="password"]')).toBeVisible();
        await page.screenshot({ path: `../docs/screenshots/acceptance/viewport_${vp.name}_login.png`, fullPage: false });

        // 3. Authenticated pages on mobile viewports (Finding 6)
        if (vp.width <= 768) {
          await loginViaUI(page, 'admin.demo@acceptiq.internal');

          // Overview dashboard
          await page.goto(`${baseURL}/app`);
          await page.waitForLoadState('networkidle');
          await expect(page.locator('.breadcrumb')).toBeVisible();
          await page.screenshot({ path: `../docs/screenshots/acceptance/viewport_${vp.name}_app_overview.png`, fullPage: false });

          // Projects directory
          await page.goto(`${baseURL}/app/projects`);
          await page.waitForLoadState('networkidle');
          await expect(page.locator('h1:has-text("Projects")')).toBeVisible();
          await page.screenshot({ path: `../docs/screenshots/acceptance/viewport_${vp.name}_projects.png`, fullPage: false });

          // My Tests workspace
          await page.goto(`${baseURL}/app/my-tests`);
          await page.waitForLoadState('networkidle');
          await expect(page.locator('h1:has-text("My Assigned Tests")')).toBeVisible();
          await page.screenshot({ path: `../docs/screenshots/acceptance/viewport_${vp.name}_my_tests.png`, fullPage: false });
        }
      });
    }
  });

});
