import { test, expect } from "@playwright/test"
import path from "node:path"
import fs from "node:fs"

const BASE_URL = process.env.PLAYWRIGHT_BASE_URL || "http://127.0.0.1:8000"
const SCREENSHOT_DIR = path.resolve("docs/screenshots/defect_001_fixes")

test.beforeAll(() => {
  if (!fs.existsSync(SCREENSHOT_DIR)) {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true })
  }
})

test.describe("Public Navigation & Defect 001 Remediation Suite", () => {
  test("Desktop navigation: header links, footer links, and dedicated pages", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 })

    // 1. Home
    await page.goto(`${BASE_URL}/`)
    await expect(page.locator("h1")).toContainText("Know what")
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "01_home_desktop.png") })

    // 2. Product page
    await page.click("nav.public-nav a:has-text('Product')")
    await expect(page).toHaveURL(`${BASE_URL}/product`)
    await expect(page.locator("h1")).toContainText("A Shared View of Business Acceptance")
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "02_product_page.png") })

    // 3. How It Works page
    await page.click("nav.public-nav a:has-text('How it works')")
    await expect(page).toHaveURL(`${BASE_URL}/how-it-works`)
    await expect(page.locator("h1")).toContainText("A Deliberate Path to Release Approval")
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "03_how_it_works_page.png") })

    // 4. Security page
    await page.click("nav.public-nav a:has-text('Security')")
    await expect(page).toHaveURL(`${BASE_URL}/security`)
    await expect(page.locator("h1")).toContainText("Security, Trust, and Verification Boundaries")
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "04_security_page.png") })

    // 5. Docs page
    await page.click("nav.public-nav a:has-text('Docs')")
    await expect(page).toHaveURL(`${BASE_URL}/docs`)
    await expect(page.locator("h1")).toContainText("AcceptIQ Documentation & Field Guide")
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "05_docs_page.png") })

    // 6. Live Demo page
    await page.click("nav.public-nav a:has-text('Live Demo')")
    await expect(page).toHaveURL(`${BASE_URL}/demo`)
    await expect(page.locator("h1")).toContainText("Interactive Staging Demonstration Hub")
    await expect(page.locator("text=ShopFlow E-Commerce Store")).toBeVisible()
    await expect(page.locator("a:has-text('Launch ShopFlow Target')")).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "06_demo_page.png") })

    // 7. Get Started page
    await page.goto(`${BASE_URL}/get-started`)
    await expect(page.locator("h1")).toContainText("Get Started with AcceptIQ")
    await expect(page.locator("text=Create a New Workspace")).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "07_get_started_page.png") })

    // 8. Contact & Support page (with interactive form submission)
    await page.goto(`${BASE_URL}/contact`)
    await expect(page.locator("h1")).toContainText("We’re Here to Help")
    await page.fill("input[name='name']", "QA Senior Evaluator")
    await page.fill("input[name='email']", "qa.evaluator@example.com")
    await page.fill("textarea[name='message']", "Testing manual acceptance navigation verification and SES setup.")
    await page.click("button:has-text('Submit Inquiry')")
    await expect(page.locator("h3:has-text('Message Received')")).toBeVisible({ timeout: 5000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "08_contact_submitted.png") })

    // 9. Privacy Policy
    await page.goto(`${BASE_URL}/privacy`)
    await expect(page.locator("h1")).toContainText("Privacy Policy")

    // 10. Terms of Service
    await page.goto(`${BASE_URL}/terms`)
    await expect(page.locator("h1")).toContainText("Terms of Service")

    // 11. Login page
    await page.click(".header-actions a.sign-in-link")
    await expect(page).toHaveURL(`${BASE_URL}/login`)
    await expect(page.getByRole("heading", { name: "Welcome back." })).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "09_login_page.png") })

    // 12. Signup page
    await page.click(".auth-meta a:has-text('Create a workspace')")
    await expect(page).toHaveURL(`${BASE_URL}/signup`)
    await expect(page.getByRole("heading", { name: "Create your workspace." })).toBeVisible()
    await expect(page.locator("text=AcceptIQ connects to Supabase Cloud Auth")).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "10_signup_page.png") })
  })

  test("Mobile navigation at 360px: drawer, links, auto-close, and zero overflow", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 640 })

    await page.goto(`${BASE_URL}/`)
    await expect(page.locator("h1")).toBeVisible()

    // Verify zero horizontal scrolling at 360px
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
    const clientWidth = await page.evaluate(() => document.documentElement.clientWidth)
    expect(scrollWidth).toBeLessThanOrEqual(clientWidth)

    // Open mobile menu
    await page.click(".menu-toggle")
    await expect(page.locator(".public-nav.open")).toBeVisible()
    await expect(page.locator(".mobile-menu-actions a:has-text('Create workspace')")).toBeVisible()
    await expect(page.locator(".mobile-menu-actions a:has-text('Sign in')")).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "11_mobile_drawer_open_360.png") })

    // Click Live Demo in mobile menu -> must navigate and auto-close drawer
    await page.click(".public-nav.open a:has-text('Live Demo')")
    await expect(page).toHaveURL(`${BASE_URL}/demo`)
    await expect(page.locator(".public-nav.open")).not.toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, "12_mobile_demo_page_360.png") })

    // Check Contact page on mobile
    await page.goto(`${BASE_URL}/contact`)
    await expect(page.locator("h1")).toContainText("We’re Here to Help")
    const contactScroll = await page.evaluate(() => document.documentElement.scrollWidth)
    expect(contactScroll).toBeLessThanOrEqual(360)
  })
})
