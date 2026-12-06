# ShopFlow E-Commerce Platform — Business Requirements Document (BRD)
**Version:** 2.1 (Release 2026.1)  
**Author:** Sarah Chen, Lead Business Analyst  
**Approved by:** David Miller, VP Product & E-Commerce  
**Target Application:** ShopFlow Staging Environment (`http://localhost:4173`)  

---

## 1. Overview and Business Context
ShopFlow is an enterprise digital commerce application providing product catalog browsing, cart calculations, promotional discounting, synthetic checkout, order tracking, and post-purchase customer cancellations.

This document defines the authoritative acceptance criteria for the Staging release. All criteria marked **Mandatory** must be confirmed by business testers with appropriate verification evidence before release approval.

---

## 2. Authentication & Account Access

### AC-01: Synthetic Customer Sign-In and Credential Boundary
- **Identifier:** AC-01
- **Location:** Section 2.1
- **Mandatory:** Yes
- **Requirement:** Active registered synthetic customer accounts must be able to sign in using valid credentials. Submissions with invalid passwords or non-existent usernames must be strictly rejected with a clear authentication failure message. Plaintext credentials or session tokens must never be logged or exposed in client payloads.
- **Expected Outcome:** Valid credentials grant access to customer account; invalid password yields 401 Unauthorized with clean error description.

---

## 3. Catalog and Shopping Cart

### AC-02: Product Catalog and Accurate Pricing
- **Identifier:** AC-02
- **Location:** Section 3.1
- **Mandatory:** Yes
- **Requirement:** The catalog must display available products with current prices from the authoritative product database. Out-of-stock items must be clearly marked and cannot be added to the cart.
- **Expected Outcome:** Product listings accurately show item name, SKU, price in INR, and inventory availability status.

### AC-03: Cart Quantity Updates and Line Totals
- **Identifier:** AC-03
- **Location:** Section 3.2
- **Mandatory:** Yes
- **Requirement:** Modifying item quantities in the shopping cart must immediately recalculate line totals (`quantity * unit_price_minor`) accurately without rounding discrepancies.
- **Expected Outcome:** Line total updates deterministically; quantity boundaries (minimum 1, maximum available inventory) are enforced.

### AC-04: Item Removal and Cart Subtotal Calculation
- **Identifier:** AC-04
- **Location:** Section 3.3
- **Mandatory:** Yes
- **Requirement:** Removing an item from the cart must immediately update the cart subtotal, item count, and eligible discount calculations.
- **Expected Outcome:** Subtotal reflects only active remaining items; removing all items transitions cart to an empty state with zero subtotal.

---

## 4. Delivery Fees and Promotions

### AC-05: Free Delivery Threshold Rule
- **Identifier:** AC-05
- **Location:** Section 4.1
- **Mandatory:** Yes
- **Requirement:** Free delivery applies **strictly when eligible cart subtotal is strictly greater than INR 1,000** (`subtotal_minor > 100000`). If the eligible subtotal is less than or equal to INR 1,000 (`subtotal_minor <= 100000`), a standard delivery fee of **INR 80** (`delivery_fee_minor = 8000`) must be charged.
- **Precedence Rule:** Delivery fee evaluation occurs on post-discount eligible subtotal.
- **Boundary Cases:**
  - Subtotal INR 999.00 -> Delivery fee INR 80.00
  - Subtotal INR 1,000.00 -> Delivery fee INR 80.00 (Must NOT be free)
  - Subtotal INR 1,001.00 -> Delivery fee INR 0.00 (Free delivery)
- **Expected Outcome:** Verified backend calculation matches strict inequality: `fee == (0 if subtotal > 100000 else 8000)`.

### AC-06: SAVE10 Promotional Discount
- **Identifier:** AC-06
- **Location:** Section 4.2
- **Mandatory:** Yes
- **Requirement:** Applying the valid coupon code `SAVE10` reduces the eligible subtotal by exactly 10%. Half-unit rounding must use round-half-up minor unit calculation (`discount_minor = (subtotal_minor * 10 + 50) // 100`).
- **Expected Outcome:** Subtotal is discounted by 10%; total payable reflects discounted subtotal plus applicable delivery fee.

### AC-07: Invalid Coupon Code Rejection
- **Identifier:** AC-07
- **Location:** Section 4.3
- **Mandatory:** Yes
- **Requirement:** Invalid, expired, or malformed coupon codes must be rejected with an informative user message and must not apply any discount to the cart.
- **Expected Outcome:** Error message displayed; cart subtotal and delivery calculations remain unaffected.

---

## 5. Checkout and Order Processing

### AC-08: Order Creation and Calculation Match
- **Identifier:** AC-08
- **Location:** Section 5.1
- **Mandatory:** Yes
- **Requirement:** Completing checkout generates a unique order reference. The order total stored on the server must exactly match the confirmed itemized calculation (`subtotal - discount + delivery_fee`). Synthetic payment token authorization only; no real payment gateway communication.
- **Expected Outcome:** Unique order record persisted with status `placed`; integer sum constraint satisfied.

### AC-09: Order Confirmation Reference
- **Identifier:** AC-09
- **Location:** Section 5.2
- **Mandatory:** Yes
- **Requirement:** After order placement, the user must be redirected to an order confirmation screen presenting the unique order reference, itemized summary, delivery address, and total amount.
- **Expected Outcome:** Confirmation view loads with persisted order details matching the placed order.

### AC-10: Order History Customer Scoping
- **Identifier:** AC-10
- **Location:** Section 5.3
- **Mandatory:** Yes
- **Requirement:** The order history view must strictly return orders belonging to the authenticated customer. Accessing, viewing, or querying orders of another customer via API or UI must be forbidden.
- **Expected Outcome:** Multi-tenant order list query filtered by customer ID; cross-customer ID requests return 404 or 403.

---

## 6. Post-Purchase Operations & Subjective Review

### AC-11: Unshipped Order Cancellation
- **Identifier:** AC-11
- **Location:** Section 6.1
- **Mandatory:** Yes
- **Requirement:** Customers may cancel any unshipped order (`status == "placed"` or `"processing"`). Upon cancellation, the order state must transition to `cancelled` and subsequent shipping workflows must be halted.
- **Expected Outcome:** Order status updated to `cancelled`; UI reflects cancellation timestamp.

### AC-12: Synthetic Refund Processing
- **Identifier:** AC-12
- **Location:** Section 6.2
- **Mandatory:** Yes
- **Requirement:** Cancelling an order must automatically produce a synthetic refund record equal to the total order payment amount. No real banking or card networks are touched; refund transaction reference must be recorded with status `completed`.
- **Expected Outcome:** Refund record created linking `order_id`, `amount_minor`, and timestamp.

### AC-13: Checkout UX Clarity Assessment
- **Identifier:** AC-13
- **Location:** Section 6.3
- **Mandatory:** No
- **Requirement:** Business testers should review the checkout progression and verify that fee breakdowns, delivery charges, and return policies are clear and understandable for non-technical retail customers.
- **Expected Outcome:** Subjective assessment recorded with tester notes and qualitative satisfaction rating (L1/L2 attestation).
