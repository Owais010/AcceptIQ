import { test, expect } from "@playwright/test";
import path from "node:path";
import fs from "node:fs";

const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:8000";
const SCREENSHOT_DIR = path.resolve("docs/screenshots/public_acceptance");

test.beforeAll(() => {
  if (!fs.existsSync(SCREENSHOT_DIR)) {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  }
});

test.describe("Section 4 — Comprehensive Public Website Acceptance", () => {
  test("1. Full Desktop Journey & Page Integrity", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });

    // A. Homepage
    await page.goto(`${BASE_URL}/`, { waitUntil: "networkidle" });
    await expect(page).toHaveTitle(/AcceptIQ/);
    await expect(page.locator("h1")).toContainText("Know what");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "01_home_1440.png") });

    // Test Theme Toggle (Light -> Dark -> Light)
    const themeBtn = page.locator(".header-actions button[aria-label*='mode' i]");
    await themeBtn.click();
    await expect(page.locator("html")).toHaveClass(/dark/);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "02_home_dark_1440.png") });
    await themeBtn.click();
    await expect(page.locator("html")).toHaveClass(/light/);

    // B. Product page via Header
    await page.click("nav.public-nav a:has-text('Product')");
    await expect(page).toHaveURL(`${BASE_URL}/product`);
    await expect(page.locator("h1")).toContainText("A Shared View of Business Acceptance");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "03_product_1440.png") });

    // C. How It Works via Header
    await page.click("nav.public-nav a:has-text('How it works')");
    await expect(page).toHaveURL(`${BASE_URL}/how-it-works`);
    await expect(page.locator("h1")).toContainText("A Deliberate Path to Release Approval");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "04_how_it_works_1440.png") });

    // D. Security via Header
    await page.click("nav.public-nav a:has-text('Security')");
    await expect(page).toHaveURL(`${BASE_URL}/security`);
    await expect(page.locator("h1")).toContainText("Security, Trust, and Verification Boundaries");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "05_security_1440.png") });

    // E. Documentation via Header
    await page.click("nav.public-nav a:has-text('Docs')");
    await expect(page).toHaveURL(`${BASE_URL}/docs`);
    await expect(page.locator("h1")).toContainText("AcceptIQ Documentation & Field Guide");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "06_docs_1440.png") });

    // F. Live Demo page via Header
    await page.click("nav.public-nav a:has-text('Live Demo')");
    await expect(page).toHaveURL(`${BASE_URL}/demo`);
    await expect(page.locator("h1")).toContainText("Interactive Staging Demonstration Hub");
    await expect(page.locator("text=ShopFlow E-Commerce Store")).toBeVisible();
    await expect(page.locator("a:has-text('Launch ShopFlow Target')")).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "07_demo_1440.png") });

    // G. Onboarding / Get Started page
    await page.goto(`${BASE_URL}/get-started`, { waitUntil: "networkidle" });
    await expect(page.locator("h1")).toContainText("Get Started with AcceptIQ");
    await expect(page.locator("text=Create a New Workspace")).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "08_get_started_1440.png") });

    // H. Contact page with REAL submission & persistence verification
    await page.goto(`${BASE_URL}/contact`, { waitUntil: "networkidle" });
    await expect(page.locator("h1")).toContainText("We’re Here to Help");
    await page.fill("input[name='name']", "Acceptance Reviewer");
    await page.fill("input[name='email']", "reviewer@acceptiq.io");
    await page.selectOption("select", "support");
    await page.fill("textarea[name='message']", "Validating genuine backend persistence for customer contact inquiries.");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "09_contact_filled_1440.png") });

    const [contactRes] = await Promise.all([
      page.waitForResponse((res) => res.url().includes("/api/v1/support/inquiries") && res.request().method() === "POST"),
      page.click("button:has-text('Submit Inquiry')"),
    ]);

    expect(contactRes.status()).toBe(200);
    const contactData = await contactRes.json();
    expect(contactData.ticket_number).toMatch(/^AIQ-\d{6}-\d{6}$/);

    await expect(page.locator("h3:has-text('Message Received')")).toBeVisible();
    await expect(page.locator("[data-testid='ticket-number']")).toContainText(contactData.ticket_number);
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "10_contact_persisted_1440.png") });

    // I. Footer Navigation Links
    await page.goto(`${BASE_URL}/`);
    await page.click("footer a:has-text('Privacy Policy')");
    await expect(page).toHaveURL(`${BASE_URL}/privacy`);
    await expect(page.locator("h1")).toContainText("Privacy Policy");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "11_privacy_1440.png") });

    await page.goto(`${BASE_URL}/`);
    await page.click("footer a:has-text('Terms of Service')");
    await expect(page).toHaveURL(`${BASE_URL}/terms`);
    await expect(page.locator("h1")).toContainText("Terms of Service");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "12_terms_1440.png") });

    // J. Login & Forgot Password & Signup
    await page.click(".header-actions a.sign-in-link");
    await expect(page).toHaveURL(`${BASE_URL}/login`);
    await expect(page.getByRole("heading", { name: "Welcome back." })).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "13_login_1440.png") });

    await page.click("a.auth-recovery");
    await expect(page).toHaveURL(`${BASE_URL}/forgot-password`);
    await expect(page.getByRole("heading", { name: "Find your way back." })).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "14_forgot_password_1440.png") });

    await page.goto(`${BASE_URL}/signup`);
    await expect(page.getByRole("heading", { name: "Create your workspace." })).toBeVisible();
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "15_signup_1440.png") });

    // K. 404 Not Found Page handling
    await page.goto(`${BASE_URL}/non-existent-page-route-404`);
    await expect(page.locator("h1")).toContainText("Page Not Found");
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "16_404_page_1440.png") });

    // L. Browser History (Back / Forward)
    await page.goBack();
    await expect(page).toHaveURL(`${BASE_URL}/signup`);
    await page.goForward();
    await expect(page).toHaveURL(`${BASE_URL}/non-existent-page-route-404`);

    // M. Page Refresh
    await page.reload({ waitUntil: "networkidle" });
    await expect(page.locator("h1")).toContainText("Page Not Found");
  });

  test("2. Mobile Navigation & Responsiveness Across Viewports", async ({ page }) => {
    const viewports = [
      { width: 360, height: 640, name: "360_mobile" },
      { width: 390, height: 844, name: "390_mobile" },
      { width: 768, height: 1024, name: "768_tablet" },
      { width: 1024, height: 768, name: "1024_desktop" },
      { width: 1920, height: 1080, name: "1920_ultrawide" },
    ];

    for (const vp of viewports) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(`${BASE_URL}/`, { waitUntil: "networkidle" });

      // Verify zero horizontal scroll overflow
      const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
      const clientWidth = await page.evaluate(() => document.documentElement.clientWidth);
      expect(scrollWidth).toBeLessThanOrEqual(clientWidth + 1); // 1px rounding margin

      if (vp.width <= 768) {
        // Test Mobile Drawer
        await page.click(".menu-toggle");
        await expect(page.locator(".public-nav.open")).toBeVisible();
        await page.screenshot({ path: path.join(SCREENSHOT_DIR, `mobile_drawer_${vp.name}.png`) });

        // Auto-close on click
        await page.click(".public-nav.open a:has-text('Docs')");
        await expect(page).toHaveURL(`${BASE_URL}/docs`);
        await expect(page.locator(".public-nav.open")).not.toBeVisible();
      }

      await page.screenshot({ path: path.join(SCREENSHOT_DIR, `home_${vp.name}.png`) });
    }
  });
});
