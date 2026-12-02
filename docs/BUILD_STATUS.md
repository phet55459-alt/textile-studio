# Textile Studio — Build Status

**Last Updated:** 2026-11-29  
**Current Phase:** Phase 9 — Separation Plate Viewer & Editor (`SRS FR-EDIT-001..015`, Verified)  
**Overall Project State:** Live Supabase PostgreSQL (`20261129_0010`) & Auth connected; Phase 8 deterministic colour separation + Phase 9 three-column Plate Viewer & Editor (`engines/separation/editor.py`, `plate_editor_service.py`, `PlateEditorWorkspace`) with affine zoom/pan/fit/100%, active-vs-visibility separation, Brush/Eraser/Fill/Connected-Region Selection/Reassign/Merge/Split/Swatch edits, config-gated morphology (`ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS=false`), bounded ZIP-snapshot Undo/Redo replay, non-destructive working drafts + Save Revision, dirty-state confirmations, and keyboard shortcuts verified cleanly across backend and Next.js builds.

---

## 1. Repository & Environment Audit

### 1.1 Workspace Contents Observed
- `documents/` — All 7 v1.0 specification documents (unchanged).
- `docs/` — Phase tracking (`BUILD_STATUS.md`), architecture decisions (`DECISIONS.md`), open questions (`OPEN_QUESTIONS.md`), traceability (`REQUIREMENTS_TRACEABILITY.md`), and ERD/schema documentation (`DATABASE.md`).
- `engines/` — Pure Python + NumPy + Pillow deterministic processing packages (`engines/palette/{analyzer,quantizer,naming,plates}.py` + `engines/separation/{engine,editor}.py`) installable cleanly via `engines/pyproject.toml`.
- `apps/api/` — FastAPI modular monolith with:
  - `app/core/`: `config.py`, `enums.py`, `logging.py`, `errors.py`, `security.py`, `rate_limit.py`
  - `app/db/`: `base.py`, `session.py`, `check.py`, `seed.py`, `seed_demo.py`
  - `app/models/` & `app/schemas/`: All entities + workspace/project/job/activity/processing/palette/separation/edit schemas
  - `app/services/`: `audit.py`, `auth/provider.py` (`SupabaseAuthProvider` + `LocalAuthProvider`), `auth/session_service.py`, `notifications/invitations.py`, `storage/backend.py`, `tasks/dispatcher.py`, `workspace/{projects_service,artwork_inspector,artwork_service,analysis_service,separation_service,plate_editor_service}.py`
  - `app/api/`: `dependencies/auth.py`, `routes/{health,auth,organizations,invitations,projects,artwork,palette,separations}.py`
  - `alembic/`: migrations `0001`–`0010` (including `auth_sessions`, `organization_invitations`, RLS, `jobs.notes`, `jobs.assigned_to_id`, project/job `AuditAction`s, `artwork_assets` preview/status/active columns, `processing_runs.source_asset_id`, `palettes` provenance/metadata/confirm fields, and separation/plate-editor `AuditAction`s)
  - `tests/`: `test_health.py`, `test_errors_and_logging.py`, `test_models_and_constraints.py`, `test_schemas.py`, `test_migrations.py`, `test_auth_and_supabase.py`, `test_rbac_and_isolation.py`, `test_projects_jobs_activity.py`, `test_artwork_upload_and_storage.py`, `test_palette_engine.py`, `test_analysis_and_palette_api.py`, `test_separation_engine.py`, `test_separation_api.py`, `test_plate_editor_engine.py`, `test_plate_editor_api.py`
- `apps/web/` — Next.js 15 + React 19 + TypeScript (strict) + Tailwind CSS with `AuthProvider`, `AppShell`, `ProtectedGate`, `/login`, `/register`, `/accept-invitation`, `/workspaces/select`, `/dashboard`, `/projects`, `/projects/[projectId]`, `/jobs/[jobId]` (`ArtworkPanel`, `PalettePanel`, `SeparationPanel`, and `PlateEditorWorkspace` three-column plate viewer & editor), `/settings/{organization,members,audit}`, shared `features/projects/*` components, and Vitest test suite.
- `infrastructure/docker/docker-compose.yml` — Optional PostgreSQL 16 + Redis 7 services.
- `.env.example`, `.gitignore`, `README.md`.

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
| **Next** | Preflight, Revisions & Export (`TS-060`–`TS-062`, `TS-070`–`TS-074`, `TS-080`–`TS-081`) | Structural preflight checks & export gate, save/reopen revisions & history, PNG + configurable TIFF + composite + JSON/CSV manifests + ZIP bundle, authorized expiring downloads | Phase 9; confirm export parameters (`OQ-PROD-04`) | Pending |
| **8** | Pilot Hardening, Benchmarks & Security Gate (`TS-102`–`TS-104`) | Playwright E2E suite, cross-tenant & upload security tests, large-image memory/runtime benchmarks, reference accuracy comparison, operational readiness gate | Phase 7 + customer fixtures | Pending |
| **9** | Production Workflow Expansion — R2 (`TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`) | Team review/approval UI, revision diff, member management UI, TIFF/PSD intake, factory profiles, validated spot channels, repeat inspection/tiling, batch jobs, validated PSD export | Phase 8 pilot acceptance + R2 customer confirmation | Deferred (R2) |
| **10** | Advanced Textile Platform — R3 (`TS-094`, `TS-120`–`TS-124`) | Colourways & palette libraries, Lab/Delta-E colour management, motif/vectorization, opt-in AI cleanup suggestions, automation/integrations | Phase 9 + explicit customer scope | Deferred (R3) |

---

## 3. Active Blockers Before Next Phase

1. **Scoped Project Sharing Policy (`OQ-AUTH-03`):** Confirm whether `Designer`/`Prepress`/`Viewer` access all organization projects or require explicit per-project assignment before Project CRUD (`TS-020`).

---

## 4. Test & Verification Status

- **Backend Lint & Type-Check:** `ruff format --check engines apps/api` (`95` files already formatted), `ruff check engines apps/api` (`All checks passed!`), `mypy engines apps/api/app` (`0` issues in `70` source files) — **Passing**.
- **Backend Tests (`pytest`):** **70 passed, 2 warnings** in `68.20s` (including all Phase 1–8 suites plus `test_plate_editor_engine.py` and `test_plate_editor_api.py` verifying brush/erase/fill bounds, connected-region selection & reassignment, split/merge/swatch edits, snapshot ZIP undo/redo replay, non-destructive working draft fork & save/discard, config-gated morphology (`ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS`), Viewer RBAC, and tenant isolation) — **Passing**.
- **Frontend Lint, Format, Type-Check & Build:** Prettier check (`All matched files use Prettier code style!`), `next lint` (`No ESLint warnings or errors`), `tsc --noEmit`, and `next build` (`14/14` static/dynamic routes compiled cleanly in `3.4s`) — **Passing**.
- **Frontend Tests (`vitest`):** **33 passed** across `8` test files in `11.86s` (`smoke.test.tsx`: 3; `auth.test.tsx`: 5; `design-system.test.tsx`: 4; `projects-jobs.test.tsx`: 4; `artwork-upload.test.tsx`: 2; `palette-analysis.test.tsx`: 9; `separation-panel.test.tsx`: 3; `plate-editor.test.tsx`: 3 covering canvas coordinate math, brush edit serialization, dirty-state warnings, undo/redo, save/reload, production gating, and Viewer restrictions) — **Passing**.
