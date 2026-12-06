# Security Policy & Architecture Controls

## Scope and Deployment Context

AcceptIQ is a portfolio/academic software engineering project demonstrating governed UAT coordination, role-based access control, consent-gated browser recording, and HMAC-authenticated backend outcome verification.

- **Public live demonstration:** `https://acceptiq-app.vercel.app`
- **Synthetic staging target:** `https://shopflow-uat.vercel.app` (contains zero real customer, payment, or personal data)

## Implemented Security Controls

1. **Authentication & Session Hardening**
   - Passwords are stored using Argon2id / bcrypt via `pwdlib`.
   - Sessions use `HttpOnly`, `SameSite` cookies (`acceptiq_session`) paired with a double-submit CSRF header check (`X-CSRF-Token` matching `acceptiq_csrf`) for state-changing requests.
   - Sessions enforce an 8-hour window with sliding renewal, server-side revocation (`POST /api/v1/auth/sessions/{id}/revoke`), and full session revocation on password change.
   - Optional Supabase Auth JWT verification validates cryptographic signatures against the project JWKS / JWT secret without trusting unverified claims.

2. **Multi-Tenant Authorization & Governance Separation**
   - Every organization, project, requirement baseline, checklist version, assignment, session, issue, and report is server-scoped to `organization_id` and `project_id`.
   - Business Owner sign-off authority (`owner` role) is strictly separated from Organization Admin, Business Analyst (`ba`), Project Manager (`pm`), Business Tester (`tester`), and QA Observer (`observer`) privileges.
   - Deterministic readiness gates and evidence level evaluations execute exclusively on the backend; AI outputs remain untrusted drafts requiring explicit human review.

3. **Evidence Integrity & Recording Privacy**
   - Single-use short-lived launch tokens are exchanged once via POST and immediately invalidated (`launch_token_consumed_at`), preventing credential reuse from URLs.
   - Cross-origin telemetry ingestion dynamically checks the `Origin` header against the exact `Project.staging_origin` bound to the active `ExecutionSession`.
   - L3 browser recording uses open-source `rrweb` strictly behind explicit user consent (`POST /sessions/{id}/consent`), with `maskAllInputs: true` and password masking enabled by default.
   - L4 backend outcome ingestion requires HMAC-SHA256 signatures over `{timestamp}.{raw_body}` (`X-Backend-Timestamp`, `X-Backend-Signature`), constant-time digest verification (`hmac.compare_digest`), freshness checks, and unique `event_id` deduplication.

4. **SSRF, XSS, Upload & Transport Safeguards**
   - Outbound Jira REST URLs and staging origin URLs reject loopback/private/link-local addresses in production (`FASTAPI_ENV=production`) unless explicitly configured for isolated development.
   - Responses enforce strict Content-Security-Policy (`frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Strict-Transport-Security` outside development.
   - Fail-closed startup checks in `backend/app/core/config.py` forbid default secrets (`changethis`), short `SECRET_KEY` values (`< 32` chars), insecure `FRONTEND_HOST` schemes, or `TEST_RATE_LIMIT_LOGIN` overrides outside development.

## Known Security Boundaries

- L4 authenticated backend events prove that the instrumented application emitted an HMAC-signed event matching the configured key; they rely on the integrity of the instrumented staging backend and secrecy of the project's signing secret.
- L3 browser replay provides contextual DOM observation only and does not prove server-side state correctness or physical human identity.
- Third-party enterprise integrations (live Atlassian Jira Cloud, custom enterprise SMTP, remote object storage) operate via sandbox adapters unless valid external credentials are configured.

## Reporting a Vulnerability

If you discover a security issue in AcceptIQ, please **do not** open a public GitHub issue with exploit details or credentials. Report privately via GitHub Private Vulnerability Reporting (Security Advisories) on this repository and allow reasonable time for investigation and remediation before public disclosure.
