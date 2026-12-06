# Textile Studio — Build Status

**Last Updated:** 2026-12-03  
**Current Phase:** Phase 15+ (Deployment Readiness + Photoshop Layered RGB PSD Export Complete Locally — see [docs/DEPLOYMENT.md](DEPLOYMENT.md) and [docs/QA_REPORT.md](QA_REPORT.md))  
**Overall Project State:** Phases 1–15 plus Photoshop-compatible Layered RGB PSD (`psd_layered`) export implemented and verified locally (`alembic` head `20261203_0012_psd_layered_export_format`): Auth/RBAC/RLS isolation, Projects/Jobs, Artwork intake & private storage, Exact & Quantized Palette Analysis, Deterministic Colour Separations, Three-Column Plate Editor & Undo/Redo, Preflight & Exports (PNG/Composite/JSON/CSV/ZIP/Layered PSD), Revisions/History/Restore, Org Admin & Audit Hardening, Stale-Task Recovery (`STALE_TASK_TIMEOUT_SECONDS`), Secret Redaction, Memory Optimization (`-24%` to `-39%` peak Python/NumPy heap), WCAG AA Touch/Focus/Canvas Hardening, Fail-Fast Staging/Production Startup Validation, `GET /api/v1/health/ready`, Sanitized Error Monitoring Hook, Temporary Storage Retention Cleanup, Isolated Backup/Restore Parity Drill, and Automated Tests.

---

## 1. Repository & Environment Audit

### 1.1 Workspace Contents Observed
- `documents/` — All 7 v1.0 specification documents (unchanged).
- `docs/` — Phase tracking (`BUILD_STATUS.md`), architecture decisions (`DECISIONS.md`), open questions (`OPEN_QUESTIONS.md`), traceability (`REQUIREMENTS_TRACEABILITY.md`), ERD/schema documentation (`DATABASE.md`), QA/benchmark report (`QA_REPORT.md`), and deployment/ops runbook (`DEPLOYMENT.md`).
  - `engines/`: `engines/palette/{analyzer,quantizer,naming,plates,validator}.py` + `engines/separation/{engine,editor,preflight,exporter,psd_exporter}.py` installable cleanly via `engines/pyproject.toml`.
- `apps/api/` — FastAPI modular monolith with:
  - `app/core/`: `config.py`, `deployment.py`, `enums.py`, `logging.py`, `monitoring.py`, `errors.py`, `security.py`, `rate_limit.py`
  - `app/db/`: `base.py`, `session.py`, `check.py`, `seed.py`, `seed_demo.py`
  - `app/models/` & `app/schemas/`: All 21 ORM tables + workspace/project/job/activity/processing/palette/separation/edit/preflight/export/revision schemas
  - `app/services/`: `audit.py`, `auth/provider.py` (`SupabaseAuthProvider` + `LocalAuthProvider`), `auth/session_service.py`, `notifications/invitations.py`, `storage/{backend,cleanup}.py`, `tasks/{dispatcher,reconciliation}.py`, `workspace/{projects_service,artwork_inspector,artwork_service,analysis_service,separation_service,plate_editor_service,preflight_service,export_service,revisions_service}.py`
  - `app/api/`: `dependencies/auth.py`, `routes/{health,auth,organizations,invitations,projects,artwork,palette,separations,exports,revisions}.py`
  - `alembic/`: migrations `0001`–`0012` (`20261203_0012_psd_layered_export_format` head, including `auth_sessions`, `organization_invitations`, RLS on Postgres `public` tables, project/job/artwork/palette/separation/edit/revision models, audit enums, and `psd_layered` export enum)
  - `scripts/`: `benchmark_pipeline.py`, `verify_backup_restore.py`
  - `tests/`: 22 test modules including `test_deployment_readiness.py` and `test_e2e_critical_journeys.py`
- `apps/web/` — Next.js 15 + React 19 + TypeScript (strict) + Tailwind CSS with hardened `next.config.ts` security headers, `AuthProvider`, `AppShell`, `ProtectedGate`, `/login`, `/register`, `/accept-invitation`, `/workspaces/select`, `/dashboard`, `/projects`, `/projects/[projectId]`, `/jobs/[jobId]` (`ArtworkPanel`, `PalettePanel`, `SeparationPanel`, `PreflightPanel`, `ExportPanel`, `RevisionHistoryPanel`, and `PlateEditorWorkspace`), `/settings/{organization,members,audit}`, shared `features/projects/*` components, and Vitest test suite (`a11y-and-responsive.test.tsx`).
- `infrastructure/docker/` — `docker-compose.yml` (local Postgres 16 + Redis 7 dev services) plus optional vendor-neutral `Dockerfile.api` and `Dockerfile.web` (`OQ-SEC-07`).
- `.env.example`, `.gitignore`, `.dockerignore`, `README.md`.

### 1.2 Remaining Infrastructure Deferred to Later Phases
- `apps/workers/`, `engines/`, private storage adapters (`local` / `s3`), project/job CRUD, and artwork intake (Phase 4+).
- Live Supabase `.env` credentials (`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET` configured by user locally).

### 1.3 Local Toolchain Observed
| Tool | Observed Status | Notes |
|---|---|---|
| Git | `2.47.1.windows.1` | Available; repository not yet initialized (`git init` needed) |
| Python | `3.12.6` (`pip 26.3`) | Available; `uv` not installed |
| Node.js | `v22.17.0` (`npm 10.9.2`) | Available; `pnpm` not installed |
| Docker / Compose | Not found on PATH | Cannot run containerized PostgreSQL/Redis locally unless installed |
| PostgreSQL CLI (`psql`) | Not found on PATH | Local DB strategy must be confirmed before Phase 1 migration verification |

---

## 2. Phase Roadmap & Progress

| Phase | Name | Scope Summary | Dependencies | Status |
|---|---|---|---|---|
| **R0** | Customer Discovery (`TS-001`–`TS-004`) | Workflow mapping, 5–10 customer artwork fixtures, downstream export contract, baseline metrics | Customer stakeholder access | Pending (External; gates production parameters, not core mask engine) |
| **0** | Repository Audit & Planning | Inspect repo/docs, map requirements, document conflicts, decisions, risks & plan | Documents in `documents/` | **Complete** |
| **1** | Foundation & Infrastructure (`TS-010`) | Git init, monorepo layout, `.env.example`, `README.md`, FastAPI foundation, Next.js + TS strict + Tailwind shell, lint/typecheck/smoke tests | Phase 0 sign-off | **Complete** |
| **2** | Database Design, Migrations & Domain Models | 19 SQLAlchemy 2.x ORM models, composite tenant FKs, centralized enums, Pydantic schemas, Alembic `0001`–`0002`, `docs/DATABASE.md`, dev-only seed CLI, DB/migration/schema tests | Phase 1 | **Complete** |
| **3** | Auth, Sessions, Org & Role Access (`TS-011`–`TS-013`, `TS-090`, `TS-092`, `TS-093`) | Supabase Auth + local test provider, HTTP-only session + CSRF cookies, refresh rotation, rate limits, invitations, 5-role RBAC dependencies, RLS migration `0003`, protected UI routes, security tests | Phase 2 | **Complete** |
| **4 (UI)** | Application Shell & Design System (`NFR-UX-001..007`) | CSS token system, responsive collapsible sidebar + modal drawer shell, `PageHeader` breadcrumbs, UI primitives (`Button`, `Input`, `Select`, `Dialog`, `ConfirmDialog`, `DropdownMenu`, `Tabs`, `Badge`, `Tooltip`, `Table`, `Card`, `Toast`), loading/empty/error states, accessibility & keyboard focus | Phase 3 | **Complete** |
| **5 (Projects/Jobs)** | Projects, Jobs, Dashboard & Activity (`TS-014`, `TS-020`, `FR-PROJ-001..009`) | Real DB-backed dashboard counts, projects search/filter/sort/pagination, project create/edit/archive/delete, job creation/assignment, server-validated job status transitions, project/job activity logs, RBAC gating, dev-only `[Demo]` seed CLI (`seed_demo`) | Phase 4 (UI) | **Complete** |
| **6 (Artwork Intake)** | Artwork Upload, Asset Storage & Preview (`TS-021`–`TS-023`, `TS-091`, `FR-UP-001..010`) | Drag/drop & picker upload UI with XHR byte progress & cancel, provisional configurable limits (`50 MB`, `100 MP`, `20,000 px`), chunked streaming + SHA-256 hashing, magic-byte + Pillow integrity/metadata inspection, private local/Supabase storage, derived PNG preview + Retry recovery, replace/remove preserving immutable source, RBAC & tenant isolation | Phase 5 | **Complete** |
| **7 (Colour Analysis & Palettes)** | Image Metadata, Colour Analysis & Palettes (`TS-030`–`TS-035`, `TS-100`, `TS-101`, `FR-COL-001..012`) | Pure deterministic `engines/palette/` analyzer + median-cut k-means quantizer, async `ProcessingRun` (`queued`/`running`/`succeeded`/`failed`) + retryability, reproducibility metadata, non-ink disclaimer, interactive palette edit/rename/lock/reorder/merge/remove & UI controls | Phase 6 | **Complete** |
| **8 (Separation & Plates)** | Separation Generation & Previews (`TS-040`–`TS-043`, `FR-SEP-001..011`) | Deterministic `exact_rgb` / `nearest_cielab` + ΔE tolerance binary masks, shared canvas `(0, 0)` alignment, async cancel/retry/failure rollback, private asset revisions, composite reconstruction & plate inspection UI | Phase 7 | **Complete** |
| **9 (Plate Viewer & Editor)** | Separation Editor & Undo/Redo (`TS-050`–`TS-057`, `FR-EDIT-001..015`) | Three-column workspace, unified affine zoom/pan/fit/100%/overlay, brush/eraser/fill/connected-region select/reassign, merge/split/swatch edits, config-gated morphology (`ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS`), snapshot undo/redo replay, non-destructive Save Revision, dirty-state guards & keyboard shortcuts | Phase 8 (`ADR-015`) | **Complete** |
| **10–11 (Preflight & Export)** | Structural Preflight & Export Deliverables (`TS-060`–`TS-062`, `TS-070`–`TS-074`) | Preflight checks & severity gates, PNG + composite + JSON/CSV manifests + ZIP bundles, gated TIFF/PSD options (`CONF-05`), authorized expiring signed downloads & retry | Phase 9 | **Complete** |
| **12 (Revisions & History)** | Revision Lineage & Non-Destructive Restore (`TS-080`–`TS-081`, `FR-REV-001..007`) | Sequential immutable revisions across uploads/palettes/separations/edits/preflight/exports, timeline & activity feed, safe non-destructive restore | Phase 11 | **Complete** |
| **13 (Org Admin & Audit)** | Organization Administration & Security Hardening (`FR-ORG-001..008`, `NFR-SEC-001..007`) | Workspace settings, member invites/roles/removal revocation, rate limiting across auth/upload/processing/export, filterable secret-free audit log | Phase 12 | **Complete** |
| **14 (QA & Release Hardening)** | QA, Performance, Accessibility & Reliability (`NFR-PERF-001..004`, `NFR-UX-007`) | Stale-task timeout reconciliation, schema/upload bounds, URL/token log redaction, `-24%..39%` engine peak heap optimization, `Dialog`/`AppShell`/canvas a11y + `44px` touch targets, E2E & a11y test suites, benchmark report (`docs/QA_REPORT.md`) | Phase 13 | **Complete (Pilot external fixtures `TS-002` pending)** |
| **15 (Deployment & Production Readiness)** | Configuration, Readiness, Backup Drill & Runbooks (`NFR-SEC-007`, `TAD §§14–21`) | Synced `.env.example`, startup config guard (`deployment.py`), `TrustedHostMiddleware`, `/api/v1/health/ready`, sanitized error monitoring hook (`monitoring.py`), `.tmp` retention cleanup (`cleanup.py`), `verify_backup_restore.py` parity drill, Next.js security headers, optional vendor-neutral Dockerfiles, and `docs/DEPLOYMENT.md` | Phase 14 | **Complete locally (Live cloud staging checks require target env/credentials)** |
| **R2** | Production Workflow Expansion (`TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`) | Team review/approval UI, revision diff, TIFF/PSD intake, factory profiles, validated spot channels, repeat inspection/tiling, batch jobs, validated PSD export | Pilot acceptance + R2 customer confirmation | Deferred (R2) |
| **R3** | Advanced Textile Platform (`TS-094`, `TS-120`–`TS-124`) | Colourways & palette libraries, Lab/Delta-E colour management, motif/vectorization, opt-in AI cleanup suggestions, automation/integrations | R2 + explicit customer scope | Deferred (R3) |

---

## 3. Active Blockers Before Pilot Onboarding

1. **External Customer Inputs (`TS-001..004`, `CONF-05`, `OQ-PROD-04..06`):** Customer sample artwork fixtures + reference separations (`TS-002`, `TS-103`), confirmed TIFF parameters (`enable_tiff_export`), target DPI rules (`preflight_target_dpi`), and signed-URL TTL (`OQ-SEC-02`) remain to be confirmed at pilot kickoff.
2. **Staging Browser & Infra Gate (`TS-104`, `OQ-SEC-03..06`, `OQ-TECH-04`):** Install/run Playwright live Chromium E2E checks, Redis/worker broker (if moving beyond single-node FastAPI `BackgroundTasks`), and Supabase Storage/DB backup restore drills before customer data onboarding.

---

## 4. Test & Verification Status (Phases 14–15+)

- **Backend Lint & Type-Check:** `ruff` (`All checks passed!` across modified engine/API/migration/script targets and edited tests) and `mypy` (`Success: no issues found in 83 source files`) — **Passing**.
- **Backend Tests (`pytest`):** **`112 passed, 2 warnings` in `108.92s`** across `22` test files (`apps/api/tests/`) including Layered RGB PSD engine/API tests, `test_deployment_readiness.py`, and `test_e2e_critical_journeys.py` — **Passing**.
- **Deployment CLI & Smoke Checks:** `python -m app.core.deployment --check`, `python -m app.services.storage.cleanup` (dry-run), `python apps/api/scripts/verify_backup_restore.py --local-drill` (`alembic_head=20261203_0012`, `21` tables, `0` checksum mismatches), and isolated local `uvicorn` HTTP `/api/v1/health` + `/api/v1/health/ready` checks — **Passing**.
- **Frontend Lint, Type-Check, Tests & Build:** `tsc --noEmit` (`0` errors), `next lint` (`No ESLint warnings or errors`), `vitest` (**`12` files / `50` tests passed** in `11.99s`), and `next build` (`Next.js 15.5.29`, `14/14` routes compiled cleanly with hardened security headers in `next.config.ts`) — **Passing**.
- **Adobe Photoshop Desktop & Live Cloud Staging (`NOT VERIFIED`):** Manual opening of generated `.psd` files in Adobe Photoshop Desktop (`FR-EXP-012`), external staging database migration, live Supabase private storage SSE/RLS verification, Playwright Chromium E2E (`TS-104`), and live remote restore remain unverified until opened in Photoshop Desktop / target environment credentials are supplied (`docs/DEPLOYMENT.md §§4–14`).
- **QA & Deployment Docs:** See [QA_REPORT.md](QA_REPORT.md) and [DEPLOYMENT.md](DEPLOYMENT.md).
