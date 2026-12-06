# AcceptIQ reuse register

Source inspection date: 2026-11-25. Owner for all entries: AcceptIQ engineering.
This records observed source and license evidence, not legal advice or runtime certification.
The supplied PS-07 specification authorizes this reuse strategy; no separate company or competition policy was supplied. Company/legal review remains a publication gate.

Reference checkouts live only in ignored `.research/`. Do not package their Git history, assets, fixtures, dependencies, or full source trees. Links below identify the audited revisions, so later upstream changes do not silently alter this record.

## Adopted foundation and selected dependencies

| Component | Revision / version inspected | License evidence | Decision and scope | Modification / validation state |
| --- | --- | --- | --- | --- |
| [Full Stack FastAPI Template](https://github.com/fastapi/full-stack-fastapi-template/tree/77e550a73bb49dd2967622c5ed11bf7a49603c93) | `77e550a73bb49dd2967622c5ed11bf7a49603c93`; backend project `0.1.0`, frontend `0.0.0` | Root `LICENSE`, MIT, copyright 2019 Sebastian Ramirez; exact text retained in `docs/licenses/fastapi-template-MIT.txt` | Coherent primary foundation: FastAPI, SQLModel/Alembic/PostgreSQL, password hashing, recovery mail templates, React/Vite, TanStack, shadcn, OpenAPI client, build/test infrastructure | Source inspected before application changes. Isolated baseline is owned by the main build; executed test commands and verification results are documented in `README.md`. Local `.env` replacement is test configuration, not an upstream code modification. Product modifications must be recorded there. |
| [Docling](https://github.com/docling-project/docling/tree/5bfd7c18efad03efa2b48ff6716f222369e5c1b6) | `5bfd7c18efad03efa2b48ff6716f222369e5c1b6`; `docling` and `docling-slim` `2.152.0` | Root `LICENSE`, MIT, copyright The Docling Contributors; exact text retained in `docs/licenses/docling-MIT.txt`; README explicitly separates model licenses | Dependency only, restricted PDF/DOCX ingestion with source provenance. Prefer model-free digital PDF and DOCX paths for local baseline; OCR unavailable must be explicit | No upstream code edits. Package resolution and conversion smoke tests are required before marking adopted runtime verified. No model weights or upstream sample documents selected for redistribution. |
| [rrweb](https://github.com/rrweb-io/rrweb/tree/41a9117f397125e0614c25c3ef7149634c419b5b) | `41a9117f397125e0614c25c3ef7149634c419b5b`; `packages/rrweb/package.json` `2.2.2` | Root `LICENSE` and package manifest, MIT, copyright 2018 Contributors; exact text retained in `docs/licenses/rrweb-MIT.txt` | Dependency only, locally hosted consented masked recording/replay in instrumented ShopFlow; no rrweb Cloud | No upstream code edits. Actual browser masking, stop, chunk limits and isolated replay tests required in Phase 4. Source inspection alone does not establish privacy compliance. |

### FastAPI source and compatibility findings

Inspected `backend/app/core/security.py`, `backend/app/core/config.py`, `backend/app/core/db.py`, `backend/app/api/routes/login.py`, `backend/app/main.py`, `backend/tests/conftest.py`, `frontend/src/hooks/useAuth.ts`, `frontend/components.json`, `frontend/playwright.config.ts`, `compose.yml`, `compose.override.yml`, root/backend `pyproject.toml`, `frontend/package.json`, `uv.lock` and `bun.lock`.

- Upstream requires Python `>=3.14,<4.0`; the audited local dependency install uses CPython 3.14.7. The initially installed system Python 3.13 is insufficient for this revision.
- This revision originally used a root uv workspace and Bun workspaces/lockfile, and was subsequently standardized onto a single root npm `package-lock.json` (`npm ci`) while keeping a single coherent lockfile per ecosystem (`uv.lock` for Python, `package-lock.json` for JavaScript).
- Password hashing uses pwdlib with Argon2 and bcrypt verification. These primitives can be reused. The starter issues long-lived JWT bearer tokens; its UI persists them in localStorage. AcceptIQ requires expiring/revocable HttpOnly cookies and CSRF protection or a documented safe alternative. The upstream state is not the target security design.
- Signup and global superuser/item access are template capabilities, not AcceptIQ organization/project policy. Disable public privilege creation and replace authorization with explicit scoped memberships and project roles.
- This source revision uses `app.frontend(...)` and FastAPI 0.141.1, so blindly downgrading FastAPI would break its actual implementation.
- `frontend/components.json` confirms the shadcn `new-york` style, non-RSC TypeScript, CSS variables, Tailwind and Lucide. Reuse primitives; do not copy upstream product branding/screenshots.
- Existing tests available for baseline include `backend/tests/crud/test_user.py`, `backend/tests/api/routes/test_users.py`, `frontend/tests/login.spec.ts`, `frontend/tests/reset-password.spec.ts`, `frontend/tests/admin.spec.ts`. Existing signup/item tests must be replaced or adapted when those product flows change; do not retain exposed signup only to make inherited tests pass.

### Docling source and compatibility findings

Inspected root `pyproject.toml`, `packages/docling/pyproject.toml`, `README.md`, `docling/document_converter.py`, `docling/backend/msword_backend.py`, `docling/pipeline/native_pdf_pipeline.py`, `docling/datamodel/pipeline_options.py`, and model-stage paths.

- The `docling` meta-package delegates to `docling-slim[standard]==2.152.0`. `docling-slim` provides the Python module and selectable extras. Its manifest supports Python `>=3.10,<4.0` and Pydantic 2, compatible at the declared dependency level with the selected starter. Binary-wheel availability and imports still need execution checks.
- `NativePdfPipeline` is explicitly model-free: it emits text items with page provenance boxes, in parser order. It does **not** reconstruct reading order, headings or tables and performs no OCR. These limits must be reflected in the source viewer and parse status.
- DOCX uses `MsWordDocumentBackend`, with explicit archive-limit helpers. Do not assume a library's archive checks replace AcceptIQ upload size, format, timeout and worker resource limits.
- `PipelineOptions` defaults `document_timeout` to `None`. Set an application limit. `enable_remote_services=False` and `allow_external_plugins=False` are useful defaults, but an unset `artifacts_path` can still cause model artifact downloads. Do not equate remote-service disablement with fully offline conversion.
- `table_structure_model.py` references `docling-project/docling-models` revision `v2.3.0`; layout selection is configurable. No model was selected or legally cleared by this audit. Before enabling model-backed PDF/OCR, record exact model revision, license, transitive native/model dependencies, offline artifact checksums, and an executed smoke test. Do not silently fetch arbitrary model weights in a document request.
- Candidate upstream tests inspected/listed: `tests/test_native_pdf_pipeline.py`, `tests/test_backend_msword.py`, `tests/test_backend_archive_limits.py`. AcceptIQ must test its own bounded adapter and retained provenance with synthetic BRDs.

### rrweb source and compatibility findings

Inspected `packages/rrweb/package.json`, `packages/rrweb/src/record/index.ts`, `packages/rrweb/src/replay/index.ts`, and the available `packages/rrweb/test/record.test.ts`, `replayer.test.ts`, `test/html/mask-text.html`.

- rrweb is a framework-independent TypeScript/DOM package; it can be imported by the Vite SDK/demo and React inspector without a service transplant. Its dependency manifest includes `@rrweb/types`, `@rrweb/utils`, `rrdom`, `rrweb-snapshot`, `@xstate/fsm`, `mitt` and `base64-arraybuffer`. Lock the installed graph and retain its distributed notices.
- The actual recorder defaults mask passwords, **not all inputs**. Explicit `maskAllInputs: true` is required. `rr-block`, `rr-mask`, selectors and masking functions are available, but AcceptIQ must apply them and test dynamic text/URLs, not simply assume safe defaults.
- `recordCanvas`, `recordCrossOriginIframes`, `collectFonts` and `inlineImages` default false. Keep invasive collection disabled; do not install console/network plugins. Avoid externally loaded resources in replay and impose a restrictive isolated replay surface.
- Recording returns a stop handler; AcceptIQ must invoke it on stop, expiry, navigation and cancellation and reject late batches on the backend.
- DOM replay remains L3 contextual evidence. No rrweb event can confer L4 outcome assurance.

## Inspected references: no code copied

All rows below have modification status **none** and runtime validation status **not run, not adopted**. Source/manifest inspection is recorded separately from executing those applications. No code, prompts, migration, UI asset or fixture from these projects is in AcceptIQ as of this audit.

| Reference | Exact revision / declared version | License evidence | Actual source / tests inspected and resulting decision |
| --- | --- | --- | --- |
| [Tesbo Test Manager](https://github.com/QAbleHQ/Tesbo-Test-Manager/tree/7cbbf52d918b8de97b6b7a1d203926ccc947320d) | `7cbbf52d918b8de97b6b7a1d203926ccc947320d`; frontend `0.1.0` | Root `LICENSE` Apache-2.0; root `NOTICE`: Tesbo Test Manager, copyright 2026 QAble Testlab | Read `Tesbo-Frontend/lib/executionMetrics.ts`, frontend manifest, `Tesbo-Backend-Nest/migrations/V119_cycle_items_field_snapshots.sql`; listed execution/cycle API/UI tests under `e2e/`. Useful principles: explicit metric denominators and frozen run fields prevent historical drift. Its Next.js 16/React 19 frontend and NestJS backend are not drop-in Vite/FastAPI modules. No code copied; if later adapting a component, first add exact paths, edits, test results and the full Apache LICENSE/NOTICE. |
| [wardenIQ](https://github.com/adlerqa/wardeniq/tree/afce653b04eb7fbe698cc6faf9c6484ea53251bf) | `afce653b04eb7fbe698cc6faf9c6484ea53251bf`; frontend `0.3.0` | Root `LICENSE`, MIT, copyright 2026 wardenIQ contributors | Read `app/testgen/prompt_builder.py`, `app/workers/generation.py`, `tests/test_prompt_exemplar_filter.py`, `app/requirements.txt`, frontend manifest. Relevant principle: reject generated prompt exemplars unsupported by source. Its MongoDB-backed stores, shared worker state, embeddings and React 18/router stack are coupled; no infrastructure/code transplanted. Author AcceptIQ's Pydantic contracts from PS-07 rather than copying prompts. |
| [ThoroTest](https://github.com/ecamuto/thorotest/tree/f388bded8094dae2b93116382f93200b19db01cf) | `f388bded8094dae2b93116382f93200b19db01cf`; `1.16.0` | Root `LICENSE`: MIT **plus Commons Clause v1.0**, copyright 2026 Enzo Camuto | Read `backend/jira_sync.py`, `backend/tests/test_jira_sync.py`, package manifest. Its tests explicitly use a fake Jira client; they are not evidence of live Jira delivery. Architecture reference only; no source, prompts or tests embedded because the selected product plan excludes this restriction. Write the Jira adapter from Atlassian's public contract. |
| [TestPilot-AI](https://github.com/rameshlakmal/TestPilot-AI/tree/c2c5594978b243af07fda41c68d8b5202d69a917) | `c2c5594978b243af07fda41c68d8b5202d69a917`; root `1.0.0` | Root `package.json` says `ISC`, but no LICENSE/COPYING/NOTICE file was found anywhere in the inspected tree (including hidden files, excluding `.git`) | Read `server/schema.js`, root manifest; schema includes explicit references and unanswered questions. Express/AJV is not the chosen backend stack. License evidence is incomplete; exclude code/prompt reuse unless the rights holder supplies an explicit applicable license/copyright text. Do not describe the project as having no license declaration. |
| [LobeHub acceptance](https://github.com/lobehub/acceptance/tree/f53a7a2a52a8996fc48fa4a8b854c6b09cba4ace) | `f53a7a2a52a8996fc48fa4a8b854c6b09cba4ace`; skill `0.10.3` | Root and `skills/acceptance/LICENSE`, Apache-2.0 | Read `skills/acceptance/references/report-schema.md`, `tests/report-recipes.test.mjs`; metadata inspected in skill header. It is an agent/CLI report workflow, not a product UAT authorization engine. Evidence descriptions are useful UX references. No runtime/skill imported; do not put autonomous execution or publishing into AcceptIQ. |
| [Kiwi TCMS](https://github.com/kiwitcms/kiwi/tree/0d5f4b1211a2bd90b53ae4c5fd2f483ab218efc3) | `0d5f4b1211a2bd90b53ae4c5fd2f483ab218efc3`; `tcms/__init__.py` `17.3` | Root `LICENSE`, GNU GPL version 2 text | Read `tcms/testruns/models.py`, `requirements/base.txt`; listed `tcms/rpc/tests/test_testrun.py` and guide. Django 6.1.3/RPC test-management architecture is separate from the selected monolith. Reference only; no copyleft source incorporation. |
| [TestPlanIt](https://github.com/testplanit/testplanit/tree/c2be9aae538cc75cb76f8ca91bf26be58b42822f) | `c2be9aae538cc75cb76f8ca91bf26be58b42822f`; application `1.2.11` | Root `LICENSE.md`: AGPL-3.0-or-later or separate commercial license | Read `testplanit/services/testRunService.ts`, application manifest; listed `testRunService.test.ts` and Jira webhook tests. Next.js/ZenStack and a broad worker topology would be an unrelated transplant. Reference only; no commercial license assumed and no source incorporated. |

Commercial sites in the specification are workflow references only. No proprietary implementation, logo, testimonial, screenshot or branded asset has been adopted.

## Dependency license spot check (installed starter baseline)

Observed package metadata on 2026-11-25; exact graph comes from the retained lockfiles. This is a spot check, not a complete SBOM or security audit.

| Package | Installed version | Declared license |
| --- | --- | --- |
| FastAPI | 0.141.1 | MIT |
| SQLModel | 0.0.47 | MIT |
| SQLAlchemy | 2.0.51 | MIT |
| Pydantic | 2.13.5 | MIT |
| Alembic | 1.20.0 | MIT |
| HTTPX | 0.28.1 | BSD-3-Clause |
| psycopg | 3.3.6 | LGPL-3.0-only |
| React / React DOM | 19.3.1 | MIT |
| Vite | 8.3.5 | MIT |
| Tailwind CSS | 4.3.3 | MIT |
| TanStack React Query | 5.105.0 | MIT |
| TanStack React Router | 1.170.46 | MIT |
| TanStack React Table | 9.3.1 | MIT |
| @hey-api/openapi-ts | 0.97.3 | MIT |
| @radix-ui/react-dialog | 1.3.1 | MIT |
| Lucide React | 1.62.0 | ISC |
| TypeScript | 6.0.3 | Apache-2.0 |
| @playwright/test | 1.64.1 | Apache-2.0 |

The starter's MIT license does not relicense its dependencies. In particular psycopg is an independently distributed LGPL library. Keep it unmodified and preserve its own license/source-access obligations in any binary/container distribution; packaging review must cover psycopg-binary and bundled native libraries too. The prohibition on copying the listed copyleft test-management applications does not erase this separate dependency obligation.

## Gates still required before release

1. Record executed inherited baseline and subsequent AcceptIQ tests; this audit makes no runtime-success claim.
2. Pin the final installed Docling/rrweb versions and complete synthetic parse/record/replay smoke tests.
3. Generate a complete dependency inventory from final Python/JavaScript locks and distributed images, inspect licenses, preserve all required license/NOTICE/source-access material, and execute vulnerability/secret scans. Dependency metadata above is not that final inventory.
4. Review any selected models, fonts, icons, image assets and fixture documents separately. No model weights or copied brand assets are approved by this register.
5. Check the final source/archive excludes `.research`, secrets, dependency/cache folders and private data. Preserve `THIRD_PARTY_NOTICES.md` and `docs/licenses/`.
6. Record company/competition/legal acceptance before public publication. A local build is not a legal certification.
