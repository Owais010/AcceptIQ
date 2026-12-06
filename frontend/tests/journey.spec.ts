import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import crypto from 'crypto';

test.describe('AcceptIQ Complete 25-Step Business Journey & Gate Verification', () => {
  test('executes end-to-end UAT lifecycle from BRD to signed release', async ({ page, request }) => {
    test.setTimeout(120000); // 2 minute timeout for the comprehensive journey

    const baseURL = process.env.PLAYWRIGHT_BASE_URL || 'http://127.0.0.1:8001';
    const shopflowURL = process.env.SHOPFLOW_URL || 'http://127.0.0.1:4173';
    let adminEmail = process.env.FIRST_SUPERUSER || 'admin@acceptiq.example';
    let adminPassword = process.env.FIRST_SUPERUSER_PASSWORD || process.env.TEST_PASSWORD;

    // In isolated QA environment, resolve credentials safely from private browser.json if present
    const browserJsonCandidates = [
      path.resolve(process.cwd(), '../.local/phase02/browser.json'),
      path.resolve(process.cwd(), '.local/phase02/browser.json'),
    ];
    for (const p of browserJsonCandidates) {
      if (fs.existsSync(p)) {
        try {
          const idData = JSON.parse(fs.readFileSync(p, 'utf-8'));
          if (idData.email && idData.password) {
            adminEmail = idData.email;
            adminPassword = idData.password;
            break;
          }
        } catch (e) {}
      }
    }
    if (!adminPassword) {
      throw new Error('FIRST_SUPERUSER_PASSWORD, TEST_PASSWORD, or browser.json must be configured in environment');
    }

    // -------------------------------------------------------------------------
    // STEP 0: Authenticate as Workspace Administrator
    // -------------------------------------------------------------------------
    console.log('[Step 0] Authenticating Administrator...');
    const loginResp = await request.post(`${baseURL}/api/v1/auth/login`, {
      data: {
        email: adminEmail,
        password: adminPassword,
      },
    });
    expect(loginResp.ok()).toBeTruthy();
    const adminUser = await loginResp.json();
    expect(adminUser.email).toBe(adminEmail);

    // Extract CSRF token from cookies
    const cookies = loginResp.headers()['set-cookie'] || '';
    const csrfMatch = cookies.match(/acceptiq_csrf=([^;]+)/);
    const csrfToken = csrfMatch ? csrfMatch[1] : '';

    const authHeaders = {
      'X-CSRF-Token': csrfToken,
    };

    // -------------------------------------------------------------------------
    // STEP 1: Create Organization and Project
    // -------------------------------------------------------------------------
    console.log('[Step 1] Creating Organization and Project...');
    const meResp = await request.get(`${baseURL}/api/v1/auth/me`);
    expect(meResp.ok()).toBeTruthy();
    const meData = await meResp.json();
    const orgId = meData.organizations.find((o: any) => o.is_admin)?.id || meData.organizations[0]?.id;
    expect(orgId).toBeDefined();

    const backendSecret = process.env.ACCEPTIQ_BACKEND_SECRET || 'test_backend_secret';
    const projKey = `SHP${Date.now().toString().slice(-6)}${Math.floor(Math.random() * 89 + 10)}`;
    const createProjResp = await request.post(`${baseURL}/api/v1/organizations/${orgId}/projects`, {
      headers: authHeaders,
      data: {
        name: `ShopFlow Checkout Platform ${projKey}`,
        key: projKey,
        description: 'Retail staging environment for UAT validation',
        staging_origin: shopflowURL,
        backend_signing_secret: backendSecret,
      },
    });
    expect(createProjResp.ok()).toBeTruthy();
    const project = await createProjResp.json();
    const projectId = project.id;
    console.log(`  -> Project created: ${project.key} (${projectId})`);

    // -------------------------------------------------------------------------
    // STEP 2: Configure Project Roles (BA, Tester, Owner)
    // -------------------------------------------------------------------------
    console.log('[Step 2] Assigning Project Roles (BA, Tester, Owner)...');
    const assignRolesResp = await request.put(`${baseURL}/api/v1/projects/${projectId}/roles`, {
      headers: authHeaders,
      data: {
        user_id: adminUser.id,
        roles: ['ba', 'tester', 'owner', 'pm'],
      },
    });
    expect(assignRolesResp.ok()).toBeTruthy();

    // -------------------------------------------------------------------------
    // STEP 3: Upload Business Requirements Document (BRD)
    // -------------------------------------------------------------------------
    console.log('[Step 3] Uploading ShopFlow BRD...');
    const brdPath = fs.existsSync(path.resolve(process.cwd(), 'fixtures/shopflow_brd.md'))
      ? path.resolve(process.cwd(), 'fixtures/shopflow_brd.md')
      : path.resolve(process.cwd(), '../fixtures/shopflow_brd.md');
    const brdContent = fs.readFileSync(brdPath);

    const uploadResp = await request.post(`${baseURL}/api/v1/projects/${projectId}/documents/upload`, {
      headers: authHeaders,
      multipart: {
        file: {
          name: 'shopflow_brd.md',
          mimeType: 'text/markdown',
          buffer: brdContent,
        },
      },
    });
    expect(uploadResp.ok()).toBeTruthy();
    const doc = await uploadResp.json();
    const docId = doc.id;
    expect(doc.status).toBe('parsed');
    console.log(`  -> BRD parsed: ${doc.filename} (${doc.sha256.slice(0, 16)}...)`);

    // -------------------------------------------------------------------------
    // STEP 4: Review and Approve Extracted Criteria
    // -------------------------------------------------------------------------
    console.log('[Step 4] Extracting & Approving Criteria in Requirement Studio...');
    const extractResp = await request.post(`${baseURL}/api/v1/projects/${projectId}/documents/${docId}/extract?mode=fixture`, {
      headers: authHeaders,
    });
    expect(extractResp.ok()).toBeTruthy();
    const criteria = await extractResp.json();
    expect(criteria.length).toBeGreaterThanOrEqual(10);

    // Approve all criteria
    for (const c of criteria) {
      const approveCrit = await request.put(`${baseURL}/api/v1/projects/${projectId}/criteria/${c.id}`, {
        headers: authHeaders,
        data: {
          status: 'approved',
          ambiguity: 'clear',
        },
      });
      expect(approveCrit.ok()).toBeTruthy();
    }

    // Formally approve document version
    const approveDocResp = await request.post(`${baseURL}/api/v1/projects/${projectId}/documents/${docId}/approve`, {
      headers: authHeaders,
    });
    expect(approveDocResp.ok()).toBeTruthy();
    const docVer = await approveDocResp.json();
    expect(docVer.is_approved).toBe(true);

    // -------------------------------------------------------------------------
    // STEP 5: Register ShopFlow Build v1.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 5] Registering Deployment Event for Build v1.0.0...');
    const registerV1Resp = await request.post(`${baseURL}/api/v1/projects/${projectId}/releases/register`, {
      headers: authHeaders,
      data: {
        build_id: 'v1.0.0',
        commit_sha: 'c0ffee1111',
        environment: 'staging',
      },
    });
    expect(registerV1Resp.ok()).toBeTruthy();
    const releaseV1 = await registerV1Resp.json();
    const releaseV1Id = releaseV1.id;
    console.log(`  -> Release v1 cycle created: ${releaseV1Id}`);

    // -------------------------------------------------------------------------
    // STEP 6: Publish Checklist for Build v1
    // -------------------------------------------------------------------------
    console.log('[Step 6] Publishing Checklist for v1...');
    const preChecklistResp = await request.get(`${baseURL}/api/v1/releases/${releaseV1Id}/checklist`);
    expect(preChecklistResp.ok()).toBeTruthy();
    const preChecklist = await preChecklistResp.json();
    for (const item of preChecklist.items) {
      if (item.verification_rule?.review_status !== 'approved' && item.review_digest) {
        const actResp = await request.post(`${baseURL}/api/v1/releases/${releaseV1Id}/checklist/items/${item.id}/activate-rule`, {
          headers: authHeaders,
          data: {
            decision: 'approved',
            expected_digest: item.review_digest,
            note: 'Approved during journey test',
            confirm_instrumentation: true,
          },
        });
        if (!actResp.ok()) {
          console.log('actResp error:', actResp.status(), await actResp.text(), 'item:', item.criterion_key, item.verification_rule);
        }
        expect(actResp.ok()).toBeTruthy();
      }
    }

    const publishV1Resp = await request.post(`${baseURL}/api/v1/releases/${releaseV1Id}/checklist/publish`, {
      headers: authHeaders,
    });
    expect(publishV1Resp.ok()).toBeTruthy();

    const checklistDataResp = await request.get(`${baseURL}/api/v1/releases/${releaseV1Id}/checklist`);
    expect(checklistDataResp.ok()).toBeTruthy();
    const checklistData = await checklistDataResp.json();
    const checklistItems = checklistData.items;
    expect(checklistItems.length).toBeGreaterThanOrEqual(10);

    // -------------------------------------------------------------------------
    // STEP 7: Assign Checklist Items to Tester
    // -------------------------------------------------------------------------
    console.log('[Step 7] Assigning Checklist Items...');
    const ac05Item = checklistItems.find((i: any) => i.criterion_key === 'AC-05');
    expect(ac05Item).toBeDefined();

    const assignResp = await request.post(`${baseURL}/api/v1/releases/${releaseV1Id}/assignments`, {
      headers: authHeaders,
      data: {
        item_id: ac05Item.id,
        tester_id: adminUser.id,
        is_required: true,
      },
    });
    expect(assignResp.ok()).toBeTruthy();
    const ac05Assignment = await assignResp.json();

    // -------------------------------------------------------------------------
    // STEP 8 & 9: Verify Release Approval Remains Strictly Blocked
    // -------------------------------------------------------------------------
    console.log('[Step 8 & 9] Verifying Readiness Gate is Blocked...');
    const readinessResp1 = await request.get(`${baseURL}/api/v1/releases/${releaseV1Id}/readiness`);
    expect(readinessResp1.ok()).toBeTruthy();
    const gate1 = await readinessResp1.json();
    expect(gate1.is_ready).toBe(false);
    expect(gate1.blockers.length).toBeGreaterThan(0);
    expect(gate1.blockers.some((b: string) => b.includes('AC-05'))).toBe(true);

    // Attempting sign-off without satisfied gate must return HTTP 400
    const prematureSignoff = await request.post(`${baseURL}/api/v1/releases/${releaseV1Id}/sign-off`, {
      headers: authHeaders,
      data: { statement: 'Unauthorized premature approval attempt' },
    });
    expect(prematureSignoff.status()).toBe(400);

    // -------------------------------------------------------------------------
    // STEP 10: Start Consented Recording Session
    // -------------------------------------------------------------------------
    console.log('[Step 10] Starting Consented Execution Session for AC-05...');
    const sessionStartResp = await request.post(`${baseURL}/api/v1/assignments/${ac05Assignment.id}/sessions/start`, {
      headers: authHeaders,
    });
    expect(sessionStartResp.ok()).toBeTruthy();
    const sessionData = await sessionStartResp.json();
    const sessionId = sessionData.session.id;

    // Give explicit consent
    const consentResp = await request.post(`${baseURL}/api/v1/sessions/${sessionId}/consent`, {
      headers: authHeaders,
      data: { consent: true },
    });
    expect(consentResp.ok()).toBeTruthy();

    // -------------------------------------------------------------------------
    // STEP 11 & 12: ShopFlow Cart Operations & Defect Detection on v1.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 11 & 12] Performing Cart Checkout in ShopFlow v1.0.0...');
    // Set ShopFlow to v1.0.0 (contains delivery fee bug) with authorized admin credentials
    const switchV1 = await request.post(`${shopflowURL}/api/build?build_id=v1.0.0`, {
      headers: { 'X-Admin-Key': backendSecret }
    });
    expect(switchV1.ok()).toBeTruthy();

    // Add Keychron Keyboard (Price: INR 1,200 = 120,000 paise > 100,000 paise threshold)
    const calcV1Resp = await request.post(`${shopflowURL}/api/cart/calculate`, {
      data: {
        items: [{ product_id: 'prod-1', quantity: 1 }],
        session_id: sessionId,
        build_id: 'v1.0.0',
        acceptiq_api_url: baseURL,
      },
    });
    expect(calcV1Resp.ok()).toBeTruthy();
    const calcV1 = await calcV1Resp.json();

    // Verification: Build v1.0.0 incorrectly charges INR 80 (8000 paise) despite subtotal > INR 1,000!
    expect(calcV1.subtotal_minor).toBe(120000);
    expect(calcV1.delivery_fee_minor).toBe(8000); // BUG DETECTED!
    console.log(`  -> Defect confirmed: delivery_fee_minor = ${calcV1.delivery_fee_minor} (Expected: 0)`);

    // -------------------------------------------------------------------------
    // STEP 13: Inspect Evidence and Evaluate Session
    // -------------------------------------------------------------------------
    console.log('[Step 13] Evaluating Evidence Session...');
    const submitSessionResp = await request.post(`${baseURL}/api/v1/sessions/${sessionId}/submit`, {
      headers: authHeaders,
    });
    expect(submitSessionResp.ok()).toBeTruthy();
    const evalResult = await submitSessionResp.json();
    expect(evalResult.verification_status).toBe('inconsistent');

    // -------------------------------------------------------------------------
    // STEP 14 & 15: Submit Business Issue & Sync with Jira
    // -------------------------------------------------------------------------
    console.log('[Step 14 & 15] Filing Defect & Syncing with Jira Sandbox...');
    const issueResp = await request.post(`${baseURL}/api/v1/releases/${releaseV1Id}/issues`, {
      headers: authHeaders,
      data: {
        title: 'AC-05 Free delivery rule violated: INR 80 fee charged on cart > INR 1,000',
        description: 'Observed delivery_fee_minor = 8000 on subtotal 120000 in build v1.0.0.',
        severity: 'major',
        session_id: sessionId,
        item_id: ac05Item.id,
      },
    });
    expect(issueResp.ok()).toBeTruthy();
    const issue = await issueResp.json();
    const issueId = issue.id;

    // Sync to Jira
    const syncResp = await request.post(`${baseURL}/api/v1/issues/${issueId}/sync`, {
      headers: authHeaders,
    });
    expect(syncResp.ok()).toBeTruthy();
    const syncedIssue = await syncResp.json();
    expect(syncedIssue.external_key).toBeDefined();
    expect(syncedIssue.status).toBe('synced');
    console.log(`  -> Jira issue synced: ${syncedIssue.external_key}`);

    // -------------------------------------------------------------------------
    // STEP 16: Verify Unresolved Issue Blocks Approval
    // -------------------------------------------------------------------------
    console.log('[Step 16] Verifying Unresolved Defect Blocks Sign-Off...');
    const readinessResp2 = await request.get(`${baseURL}/api/v1/releases/${releaseV1Id}/readiness`);
    const gate2 = await readinessResp2.json();
    expect(gate2.is_ready).toBe(false);
    expect(gate2.blockers.some((b: string) => b.includes(syncedIssue.external_key))).toBe(true);

    // -------------------------------------------------------------------------
    // STEP 17 & 18: Register Corrected Build v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 17 & 18] Registering Corrected Build v2.0.0...');
    const registerV2Resp = await request.post(`${baseURL}/api/v1/projects/${projectId}/releases/register`, {
      headers: authHeaders,
      data: {
        build_id: 'v2.0.0',
        commit_sha: 'c0ffee2222',
        environment: 'staging',
      },
    });
    expect(registerV2Resp.ok()).toBeTruthy();
    const releaseV2 = await registerV2Resp.json();
    const releaseV2Id = releaseV2.id;

    // Review rules and publish checklist for v2
    const preChecklistV2Resp = await request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/checklist`);
    expect(preChecklistV2Resp.ok()).toBeTruthy();
    const preChecklistV2 = await preChecklistV2Resp.json();
    for (const item of preChecklistV2.items) {
      if (item.verification_rule?.review_status !== 'approved' && item.review_digest) {
        await request.post(`${baseURL}/api/v1/releases/${releaseV2Id}/checklist/items/${item.id}/activate-rule`, {
          headers: authHeaders,
          data: {
            decision: 'approved',
            expected_digest: item.review_digest,
            note: 'Approved during journey test',
            confirm_instrumentation: true,
          },
        });
      }
    }
    const pubV2Resp = await request.post(`${baseURL}/api/v1/releases/${releaseV2Id}/checklist/publish`, { headers: authHeaders });
    expect(pubV2Resp.ok()).toBeTruthy();

    const checklistV2Data = await (await request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/checklist`)).json();
    const ac05V2Item = checklistV2Data.items.find((i: any) => i.criterion_key === 'AC-05');
    expect(ac05V2Item).toBeDefined();

    // Assign to tester
    const assignV2Resp = await request.post(`${baseURL}/api/v1/releases/${releaseV2Id}/assignments`, {
      headers: authHeaders,
      data: {
        item_id: ac05V2Item.id,
        tester_id: adminUser.id,
        is_required: true,
      },
    });
    const ac05V2Assignment = await assignV2Resp.json();

    // -------------------------------------------------------------------------
    // STEP 19: Complete Mandatory Tests for Build v2.0.0
    // -------------------------------------------------------------------------
    console.log('[Step 19] Testing Corrected Free Delivery on Build v2.0.0...');
    // Switch ShopFlow to corrected build v2.0.0 with authorized admin credentials
    const switchV2 = await request.post(`${shopflowURL}/api/build?build_id=v2.0.0`, {
      headers: { 'X-Admin-Key': backendSecret }
    });
    expect(switchV2.ok()).toBeTruthy();

    // Start session on v2
    const sessionV2Start = await request.post(`${baseURL}/api/v1/assignments/${ac05V2Assignment.id}/sessions/start`, { headers: authHeaders });
    const sessionV2Data = await sessionV2Start.json();
    const sessionV2Id = sessionV2Data.session.id;
    await request.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/consent`, { headers: authHeaders, data: { consent: true } });

    // In ShopFlow v2, calculate cart: INR 1,200 must yield delivery_fee = 0 (FREE!)
    const calcV2Resp = await request.post(`${shopflowURL}/api/cart/calculate`, {
      data: {
        items: [{ product_id: 'prod-1', quantity: 1 }],
        session_id: sessionV2Id,
        build_id: 'v2.0.0',
        acceptiq_api_url: baseURL,
      },
    });
    const calcV2 = await calcV2Resp.json();
    expect(calcV2.subtotal_minor).toBe(120000);
    expect(calcV2.delivery_fee_minor).toBe(0); // FREE DELIVERY RULE SATISFIED!

    // Place order to emit final outcome
    await request.post(`${shopflowURL}/api/orders/checkout`, {
      data: {
        items: [{ product_id: 'prod-1', quantity: 1 }],
        customer_email: 'sarah.tester@synthetic.internal',
        shipping_address: '123 Staging Lane',
        session_id: sessionV2Id,
        build_id: 'v2.0.0',
        acceptiq_api_url: baseURL,
      },
    });

    // Submit and evaluate v2 session
    const evalV2Resp = await request.post(`${baseURL}/api/v1/sessions/${sessionV2Id}/submit`, { headers: authHeaders });
    const evalV2 = await evalV2Resp.json();
    expect(evalV2.verification_status).toBe('verified');
    expect(evalV2.session.achieved_assurance_level).toBe('L4');
    console.log('  -> Build v2 verified with L4 Trusted Backend Assurance!');

    // Pass any remaining mandatory items in v2 checklist matching their exact rules:
    for (const item of checklistV2Data.items) {
      if (item.id !== ac05V2Item.id && item.is_mandatory) {
        const assign = await (await request.post(`${baseURL}/api/v1/releases/${releaseV2Id}/assignments`, {
          headers: authHeaders,
          data: { item_id: item.id, tester_id: adminUser.id, is_required: true },
        })).json();
        const sStart = await (await request.post(`${baseURL}/api/v1/assignments/${assign.id}/sessions/start`, { headers: authHeaders })).json();
        await request.post(`${baseURL}/api/v1/sessions/${sStart.session.id}/consent`, { headers: authHeaders, data: { consent: true } });

        // Record meaningful browser events with distinct actions and targets related to the item's rule
        const ruleEvent = item.verification_rule?.event || "user.action";
        await request.post(`${baseURL}/api/v1/sessions/${sStart.session.id}/browser-events`, {
          headers: authHeaders,
          data: {
            events: [
              { event_type: "click", payload: { action: "click", selector: "#cart-icon", path: "/cart" } },
              { event_type: "input", payload: { action: "input", selector: "#search-input", target: "search", value: "test" } },
              { event_type: ruleEvent, payload: { action: ruleEvent, selector: "#apply-btn", path: "/checkout" } }
            ]
          }
        });

        // If rule requires trusted_event (L4):
        if (item.verification_rule?.trusted_event) {
          const rawTe = item.verification_rule.trusted_event;
          const te = String(rawTe).split(',')[0].trim();
          let attrs: any = {
            status: "completed",
            error_count: 0,
            cross_tenant_records: 0,
            discount_applied: true,
            delivery_fee_minor: 0,
            transfer_status: "settled",
            balance_reconciled: true,
            total_minor: 108000,
            subtotal_minor: 120000,
            discount_minor: 12000,
            coupon_code: "SAVE10",
            discount_rate: 0.10,
            amount_minor: 108000,
            order_total_minor: 108000,
          };
          const outcomePayload = {
            session_id: sStart.session.id,
            event_id: `evt-${assign.id}`,
            event_type: te,
            build_id: "v2.0.0",
            attributes: attrs,
          };
          const rawBody = JSON.stringify(outcomePayload);
          const nowTs = Math.floor(Date.now() / 1000);
          const canonical = `${nowTs}.${rawBody}`;
          const sig = crypto.createHmac('sha256', backendSecret).update(canonical).digest('hex');

          await request.post(`${baseURL}/api/v1/integrations/evidence/outcome`, {
            headers: {
              'Content-Type': 'application/json',
              'X-Backend-Timestamp': String(nowTs),
              'X-Backend-Signature': `t=${nowTs},v1=${sig}`,
            },
            data: rawBody,
          });
        }

        // If L2 artifact support is needed:
        if (item.min_assurance_level === "L2") {
          const validPngBase64 = "iVBORw0KGgoAAAANSUhEUgAAAGQAAABkCAYAAABw4pVUAAAALklEQVR42u3BAQ0AAADCoPdPbQ43oAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAB4MwYnAAHN0d1HAAAAAElFTkSuQmCC";
          const validPngBuffer = Buffer.from(validPngBase64, 'base64');
          await request.post(`${baseURL}/api/v1/sessions/${sStart.session.id}/artifacts`, {
            headers: authHeaders,
            multipart: {
              file: {
                name: "catalog_verified.png",
                mimeType: "image/png",
                buffer: validPngBuffer,
              }
            }
          });
        }

        const sub = await (await request.post(`${baseURL}/api/v1/sessions/${sStart.session.id}/submit`, { headers: authHeaders })).json();
        if (sub.verification_status !== "verified") {
          console.log(`Failed item: ${item.criterion_key}`, sub);
        }
        expect(sub.verification_status).toBe("verified");
      }
    }

    // -------------------------------------------------------------------------
    // STEP 20: Resolve and Reconcile Defect
    // -------------------------------------------------------------------------
    console.log('[Step 20] Resolving Defect in Jira Issue Center...');
    const resolveResp = await request.patch(`${baseURL}/api/v1/issues/${issueId}`, {
      headers: authHeaders,
      data: { status: 'resolved' },
    });
    expect(resolveResp.ok()).toBeTruthy();

    // -------------------------------------------------------------------------
    // STEP 21: Verify All Readiness Conditions are Satisfied
    // -------------------------------------------------------------------------
    console.log('[Step 21] Verifying Readiness Gate Passes for Build v2.0.0...');
    const readinessV2Resp = await request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/readiness`);
    const gateV2 = await readinessV2Resp.json();
    console.log('gateV2 blockers:', gateV2.blockers);
    console.log('gateV2 metrics:', gateV2.metrics);
    expect(gateV2.is_ready).toBe(true);
    expect(gateV2.blockers.length).toBe(0);
    expect(gateV2.metrics.passed_mandatory).toBe(gateV2.metrics.mandatory_count);
    console.log('  -> Release v2 is READY for human business owner sign-off!');

    // -------------------------------------------------------------------------
    // STEP 22 & 23: Human Business Owner Formal Approval
    // -------------------------------------------------------------------------
    console.log('[Step 22 & 23] Authorized Business Owner Sign-Off...');
    const approvalStatement = 'Formally approved for production. All mandatory acceptance criteria verified with L4 backend evidence on build v2.0.0.';
    const signoffResp = await request.post(`${baseURL}/api/v1/releases/${releaseV2Id}/sign-off`, {
      headers: authHeaders,
      data: { statement: approvalStatement },
    });
    expect(signoffResp.ok()).toBeTruthy();
    const approval = await signoffResp.json();
    expect(approval.action).toBe('approved');
    expect(approval.canonical_digest).toBeDefined();
    expect(approval.canonical_digest.length).toBe(64);
    console.log(`  -> Release signed off! SHA-256 Digest: ${approval.canonical_digest.slice(0, 16)}...`);

    // -------------------------------------------------------------------------
    // STEP 24: Download and Validate PDF and JSON Audit Reports
    // -------------------------------------------------------------------------
    console.log('[Step 24] Downloading and Validating PDF & JSON Reports...');
    const pdfResp = await request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/audit-report.pdf`);
    expect(pdfResp.ok()).toBeTruthy();
    const pdfBytes = await pdfResp.body();
    expect(pdfBytes.length).toBeGreaterThan(1000);
    expect(pdfBytes.slice(0, 4).toString('utf-8')).toBe('%PDF');
    console.log(`  -> Valid PDF Certificate: ${pdfBytes.length} bytes`);

    const jsonResp = await request.get(`${baseURL}/api/v1/releases/${releaseV2Id}/audit-report.json`);
    expect(jsonResp.ok()).toBeTruthy();
    const jsonReport = await jsonResp.json();
    expect(jsonReport.release.id).toBe(releaseV2Id);
    expect(jsonReport.release.build_id).toBe('v2.0.0');
    expect(jsonReport.sign_off.action).toBe('approved');
    expect(jsonReport.checklist_summary.length).toBeGreaterThanOrEqual(10);
    console.log('  -> Valid JSON Audit Certificate confirmed.');

    // -------------------------------------------------------------------------
    // STEP 25: Verify UI Navigation and Presentation
    // -------------------------------------------------------------------------
    console.log('[Step 25] Verifying Sign-Off Center in Browser UI...');
    await page.goto('/login');
    await page.fill('input[type="email"]', adminEmail);
    await page.fill('input[type="password"]', adminPassword);
    await page.click('button:has-text("Sign in")');
    await page.waitForURL(/\/app/);

    await page.goto(`/app/releases/${releaseV2Id}/sign-off`);
    await page.waitForLoadState('networkidle');
    await expect(page.locator('text=Sign-Off Center')).toBeVisible();
    await page.screenshot({ path: `../docs/screenshots/signoff_center_approved.png`, fullPage: false });

    console.log('================================================================');
    console.log('  ALL 25 BUSINESS JOURNEY STEPS SUCCESSFULLY COMPLETED & VERIFIED');
    console.log('================================================================');
  });
});
