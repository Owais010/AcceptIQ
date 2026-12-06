# VaultBank Enterprise Core Banking — Cross-Border Wire & Anti-Money Laundering BRD
**Version:** 6.1.0  
**Domain:** Financial Services & FinTech  
**Classification:** Bank Regulatory Secret

---

## 1. Compliance & Architecture
VaultBank core ledger processes SWIFT ISO 20022 payment messages, sanctions screening lists, and automated suspicious activity reporting (SAR).

## 2. Business Requirements

### BR-FIN-01: High-Value Cross-Border Transaction Dual Approval (Mandatory)
Any outward cross-border telegraphic transfer or wire request exceeding USD 50,000.00 (or foreign currency equivalent) must require two distinct executive approval signatures: one from an authorized Treasury Officer and one from an independent Compliance Officer. Neither approver may be the transfer originator.
- **Source Section:** 2.1 Wire Authorization Matrix
- **Boundary:** Exactly USD 50,000.00 requires only single Treasury Officer approval.

### BR-FIN-02: OFAC Sanctions PEP Screen Blocking (Mandatory)
Before a wire message is queued for network dispatch, all beneficiary and originating entity names must be screened against the latest OFAC Specially Designated Nationals (SDN) catalog. A fuzzy match score of 85.0% or greater must trigger an automatic freeze (`FUNDS_HELD_SANCTIONS`) and lock the account from further outbound transactions.
- **Source Section:** 2.2 Sanctions Compliance

### BR-FIN-03: Real-Time FX Margin and Spread Formula (Mandatory)
For foreign currency exchanges, the customer rate must be derived as: `Mid_Market_Rate * (1 + 0.0075)` for retail tier, and `Mid_Market_Rate * (1 + 0.0025)` for commercial tier. Rates must refresh every 5 seconds; quotes older than 15 seconds must be declared stale and re-quoted.
- **Source Section:** 2.3 Foreign Exchange Trading

### BR-FIN-04: Investment Portfolio Market Sentiment Digest (Optional)
High-net-worth clients may receive insightful weekly market sentiment summaries highlighting promising sectors if market conditions seem favorable.
- **Source Section:** 2.4 Private Wealth Services
- **Ambiguity Notice:** Non-deterministic criteria ("insightful", "promising", "favorable") without quantitative risk models.
