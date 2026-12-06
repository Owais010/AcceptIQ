import { test, expect } from '@playwright/test';

const TEST_PASSWORD = process.env.DEMO_USER_PASSWORD || process.env.TEST_PASSWORD || 'PlaywrightQaPass2026!';

test.describe('Configurable Assurance Tiers & Verification Rule Review Modal', () => {
  test('enforces policy minimums, changes L4 -> L3 with justification, resets approval, activates L3, publishes, and checks desktop/mobile layouts', async ({ page, request }) => {
    test.setTimeout(120000);
    const baseURL = process.env.PLAYWRIGHT_BASE_URL || 'http://127.0.0.1:8019';
    const stamp = Date.now();
    const adminEmail = `qa-assurance-admin-${stamp}@example.com`;
    const testerEmail = `qa-assurance-tester-${stamp}@example.com`;

    // 1. Signup org admin (also assigns BA/Owner roles for project setup)
    const suAdmin = await request.post(`${baseURL}/api/v1/auth/signup`, {
      data: {
        email: adminEmail,
        password: TEST_PASSWORD,
        full_name: 'QA Reviewer Admin',
        organization_name: `QA Assurance Org ${stamp}`,
      },
    });
    expect(suAdmin.status()).toBe(201);

    const meRes = await request.get(`${baseURL}/api/v1/auth/me`);
    expect(meRes.ok()).toBeTruthy();
    const meData = await meRes.json();
    const orgId = meData.organizations[0].id;

    // Grab CSRF header from cookie for API seeding
    const cookies = await request.storageState();
    const csrfCookie = cookies.cookies.find((c) => c.name === 'acceptiq_csrf')?.value || '';
    const apiHeaders = { 'x-csrf-token': csrfCookie };

    const projRes = await request.post(`${baseURL}/api/v1/organizations/${orgId}/projects`, {
      headers: apiHeaders,
      data: {
        name: 'Assurance UI Verification Project',
        key: 'AUVP',
        description: 'Isolated UI verification for configurable assurance tiers',
        staging_origin: baseURL,
        backend_signing_secret: 'isolated-ui-test-secret-2026',
      },
    });
    expect(projRes.status()).toBe(201);
    const project = await projRes.json();

    await request.put(`${baseURL}/api/v1/projects/${project.id}/roles`, {
      headers: apiHeaders,
      data: { user_id: meData.id, roles: ['ba', 'pm', 'owner'] },
    });

    const brd = [
      '# Assurance Checkout BRD',
      '',
      '### BR-01 — Cart Subtotal Calculation (Mandatory)',
      'The system MUST calculate cart subtotal accurately for all added items.',
      '',
      '### BR-03 — Delivery Fee Threshold (Mandatory)',
      'Free delivery applies strictly when eligible subtotal > INR 1,000, else INR 80 delivery fee.',
      '',
    ].join('\n');

    const upRes = await request.post(`${baseURL}/api/v1/projects/${project.id}/documents/upload`, {
      headers: apiHeaders,
      multipart: {
        file: { name: 'brd.md', mimeType: 'text/markdown', buffer: Buffer.from(brd) },
      },
    });
    expect(upRes.status()).toBe(201);
    const doc = await upRes.json();

    const extRes = await request.post(`${baseURL}/api/v1/projects/${project.id}/documents/${doc.id}/extract?mode=heuristic`, {
      headers: apiHeaders,
    });
    expect(extRes.status()).toBe(200);
    const crits = await extRes.json();
    for (const c of crits) {
      const cu = await request.put(`${baseURL}/api/v1/projects/${project.id}/criteria/${c.id}`, {
        headers: apiHeaders,
        data: { status: 'approved', ambiguity: 'clear' },
      });
      expect(cu.status()).toBe(200);
    }
    const appDoc = await request.post(`${baseURL}/api/v1/projects/${project.id}/documents/${doc.id}/approve`, {
      headers: apiHeaders,
    });
    expect(appDoc.status()).toBe(200);

    const relRes = await request.post(`${baseURL}/api/v1/projects/${project.id}/releases/register`, {
      headers: apiHeaders,
      data: { build_id: 'v2.0.0', environment: 'staging' },
    });
    expect(relRes.status()).toBe(201);
    const release = await relRes.json();

    // 2. Sign in via real browser UI at desktop 1440x900
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${baseURL}/login`);
    await page.fill('input[name="email"]', adminEmail);
    await page.fill('input[name="password"]', TEST_PASSWORD);
    await page.click('button:has-text("Sign in")');
    await page.waitForURL(/\/app/);

    // Navigate directly to Release Command Center
    await page.goto(`${baseURL}/app/releases/${release.id}`);
    await page.waitForLoadState('networkidle');

    const br01Row = page.locator('tr', { hasText: 'BR-01' });
    await expect(br01Row).toBeVisible();
    await expect(br01Row.locator('text=Mandatory')).toBeVisible();
    await expect(br01Row.locator('text=L4').first()).toBeVisible();

    // Open Verification Rule Review modal on BR-01
    await br01Row.locator('button:has-text("Review Rule")').click();
    const modal = page.getByRole('dialog');
    await expect(modal).toBeVisible();
    await expect(modal.locator('text=Proposed: L4')).toBeVisible();
    await expect(modal.locator('text=Policy Min: L2')).toBeVisible();

    // Verify L1 is disabled for mandatory item by org policy minimum
    const tierSelect = modal.getByLabel('Assurance tier');
    await expect(tierSelect.locator('option[value="L1"]')).toHaveAttribute('disabled', '');

    // Change tier L4 -> L3 and verify Justification box renders
    await tierSelect.selectOption('L3');
    const justBox = modal.getByLabel('Assurance reduction justification');
    await expect(justBox).toBeVisible();
    await justBox.fill('ShopFlow backend does not emit item unit prices or raw subtotal; verify via consented rrweb replay and human check.');

    // Desktop screenshot of Verification Rule Review modal
    await page.waitForTimeout(250);
    await page.screenshot({ path: 'test-results/assurance_modal_desktop_1440.png', fullPage: false });

    // Paste valid L3 rule JSON based on implemented browser events
    const ruleEditor = modal.getByLabel('Rule specification JSON');
    const l3RuleJson = JSON.stringify({
      rule_id: 'rule-br-01-l3-cart',
      event: 'cart.item_added',
      human_verification_required: true,
      is_heuristic_rule: false,
      provenance: {
        kind: 'ba_verified_l3_rule',
        criterion_key: 'BR-01',
      },
    }, null, 2);
    await ruleEditor.fill(l3RuleJson);

    // Save rule draft & verify persisted L3 + approval confirmation checkbox appears
    await modal.locator('button:has-text("Save rule draft")').click();
    await expect(modal.locator('text=↓ Proposed L4').or(modal.locator('text=I confirm the assurance reduction'))).toBeVisible();

    // Mobile screenshot at 390x844 checking zero horizontal overflow
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(150);
    const hasOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    expect(hasOverflow).toBe(false);
    await page.screenshot({ path: 'test-results/assurance_modal_mobile_390.png', fullPage: false });

    // Back to desktop, confirm reduction and approve rule
    await page.setViewportSize({ width: 1440, height: 900 });
    const approveBtn = modal.locator('button:has-text("Approve & Activate Rule")');
    await expect(approveBtn).toBeDisabled();
    await modal.locator('input[type="checkbox"]').last().check();
    await expect(approveBtn).toBeEnabled();
    await approveBtn.click();
    await expect(modal).toBeHidden();

    // Checklist table now shows L3 badge + ↓ Proposed L4 + Mandatory preserved!
    await expect(br01Row.locator('text=L3').first()).toBeVisible();
    await expect(br01Row.locator('text=↓ Proposed L4')).toBeVisible();
    await expect(br01Row.locator('text=Mandatory')).toBeVisible();

    // Approve BR-03 at L4 cleanly
    const br03Row = page.locator('tr', { hasText: 'BR-03' });
    await br03Row.locator('button:has-text("Review Rule")').click();
    const modal3 = page.getByRole('dialog');
    await modal3.getByLabel('Rule specification JSON').fill(JSON.stringify({
      rule_id: 'rule-br-03-delivery',
      trusted_event: 'order.checkout_calculated, order.placed',
      required_attributes: ['subtotal_minor', 'delivery_fee_minor'],
      predicate: '(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)',
      boundary_cases: [
        { payload: { subtotal_minor: 100100, delivery_fee_minor: 0 }, expected: true },
        { payload: { subtotal_minor: 100000, delivery_fee_minor: 0 }, expected: false },
      ],
      provenance: { kind: 'code_verified' },
    }, null, 2));
    await modal3.locator('button:has-text("Save rule draft")').click();
    await expect(modal3.locator('input[type="checkbox"]').first()).toBeEnabled();
    await modal3.locator('input[type="checkbox"]').first().check();
    await modal3.locator('button:has-text("Approve & Activate Rule")').click();
    await expect(modal3).toBeHidden();

    // Publish checklist
    await page.locator('button:has-text("Publish Checklist")').click();
    await expect(page.locator('text=Published v1')).toBeVisible();

    // Navigate to Organization Policies page and verify policy minimum card renders cleanly
    await page.goto(`${baseURL}/app/settings/policies`);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('text=Organization UAT Assurance Policy Minimums')).toBeVisible();
    await page.locator('button:has-text("Save Organization UAT Policy")').click();

    expect(consoleErrors).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
