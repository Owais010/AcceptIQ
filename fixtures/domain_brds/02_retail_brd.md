# OmniRetail Multi-Brand Commerce — Dynamic Pricing & Loyalty Points BRD
**Version:** 3.1.2  
**Domain:** Retail & E-Commerce  
**Classification:** Commercial Internal

---

## 1. Overview & Objective
OmniRetail manages promotional checkout, coupon aggregation, and multi-tier loyalty point redemption across web and mobile storefronts.

## 2. Business Requirements

### BR-RET-01: Tier-1 Loyalty Points Redemption Cap (Mandatory)
Customers with Silver tier membership may redeem up to a maximum of 2,500 points (value: INR 25.00) per order, provided the cart subtotal is strictly greater than INR 500.00. Under no circumstances may point redemption reduce shipping fees or applicable GST.
- **Source Section:** 2.1 Loyalty Engine Rules
- **Boundary:** Subtotal of exactly INR 500.00 does not qualify for points redemption.

### BR-RET-02: Promotional Bundle Discount Application (Mandatory)
When a customer purchases a mechanical keyboard and a mouse in a single transaction, the checkout engine must apply a bundle discount of 15% to the lower-priced item. The discount must be deducted prior to calculating sales tax.
- **Source Section:** 2.2 Bundle Matrix
- **Boundary:** If either item is returned, the bundle discount is fully revoked from the refund amount.

### BR-RET-03: Surge Demand Surcharge Exemption (Mandatory)
During peak flash sale windows, standard orders carry an INR 40.00 handling surcharge. However, Gold and Platinum members are strictly exempt from surge surcharges regardless of order volume or cart size.
- **Source Section:** 2.3 Surge Pricing Rules

### BR-RET-04: Personalized AI Recommendation Display (Optional)
The checkout drawer should show attractive recommended accessory products that the customer might like based on their recent clicks.
- **Source Section:** 2.4 Merchandising UX
- **Ambiguity Notice:** Contains qualitative recommendations ("attractive", "might like") lacking defined ranking algorithms or performance SLAs.
