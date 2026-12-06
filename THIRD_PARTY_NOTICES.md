# Third-party notices

AcceptIQ reuses open-source components. Inherited work is not presented as original AcceptIQ work. This notice accompanies the selected foundation/dependencies and must remain in source and release distributions with `docs/licenses/`.

## Full Stack FastAPI Template

- Upstream: https://github.com/fastapi/full-stack-fastapi-template
- Audited revision: `77e550a73bb49dd2967622c5ed11bf7a49603c93`
- Copyright (c) 2019 Sebastián Ramírez
- License: MIT. Complete unmodified text: [docs/licenses/fastapi-template-MIT.txt](docs/licenses/fastapi-template-MIT.txt).
- Scope: application foundation, authentication primitives, database/migration setup, frontend primitives and tooling. AcceptIQ-specific changes and reuse verification are recorded in `docs/REUSE_REGISTER.md`.

## Docling

- Upstream: https://github.com/docling-project/docling
- Audited revision: `5bfd7c18efad03efa2b48ff6716f222369e5c1b6`; source package version `2.152.0`.
- Copyright The Docling Contributors
- License: MIT. Complete unmodified text: [docs/licenses/docling-MIT.txt](docs/licenses/docling-MIT.txt).
- Scope: selected dependency for PDF/DOCX conversion. Actual installed version must be recorded in the project lockfile before runtime adoption is complete.
- Model weights are separately licensed. No model weights are bundled or cleared by this notice. OCR/model-backed features require their own recorded license and verification.

## rrweb

- Upstream: https://github.com/rrweb-io/rrweb
- Audited revision: `41a9117f397125e0614c25c3ef7149634c419b5b`; source package version `2.2.2`.
- Copyright (c) 2018 Contributors (https://github.com/rrweb-io/rrweb/graphs/contributors)
- License: MIT. Complete unmodified text: [docs/licenses/rrweb-MIT.txt](docs/licenses/rrweb-MIT.txt).
- Scope: local recording/replay dependency. `demo-app/static/rrweb.min.js` is an unmodified copy of installed rrweb 2.2.2 `dist/rrweb.umd.min.cjs`; SHA-256 `634aae0583bf9d1a857307d28fb49c98c14210929e22166fb150f3ae83d91cca`. The MIT notice above accompanies this redistributed bundle. No rrweb Cloud service or upstream branding is adopted.

## Other dependency obligations

Dependencies retain their own licenses; the template's MIT license does not apply to the whole dependency graph. The inspected starter includes, among others, MIT packages (FastAPI, SQLModel, SQLAlchemy, Pydantic, Alembic, React, Vite, Tailwind, TanStack and Radix), BSD-3-Clause HTTPX, ISC Lucide, Apache-2.0 TypeScript/Playwright, and LGPL-3.0-only psycopg.

Keep installed dependency license/NOTICE files intact. Before shipping containers or binary bundles, aggregate the final dependency and native-library notices and satisfy applicable source/replacement requirements. The source audit's spot check is not a complete distribution inventory; this remains a release gate.

## References excluded from incorporation

Tesbo Test Manager, wardenIQ, ThoroTest, TestPilot-AI, LobeHub acceptance, Kiwi TCMS and TestPlanIt were inspected as specified. No code, prompts, tests, fixture assets or UI assets from those projects have been incorporated as of the Phase 0 source audit. Their exact revisions, license observations and exclusion decisions appear in [docs/REUSE_REGISTER.md](docs/REUSE_REGISTER.md).

Tesbo's Apache-2.0 LICENSE and NOTICE must be retained if a component is later copied. ThoroTest's Commons Clause restriction, Kiwi's GPL and TestPlanIt's AGPL/commercial terms are not treated as permissive grants for this build. TestPilot-AI declares ISC in package metadata but lacks a license/copyright file in the inspected source; no reuse clearance is assumed.

No proprietary commercial reference assets or code are included. Original AcceptIQ branding and synthetic data must remain distinct from upstream work.
