# Textile Studio — Build Status

**Last Updated:** 2026-12-08  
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
| **16 (Rotary Accuracy & Production)** | Rotary-Screen Separation Accuracy & Engraving Deliverables (`ADR-016`) | Ground-truth accuracy benchmark + CLI, spot separation core (JPEG chroma restoration, adaptive denoise, blend-aware halo suppression, Potts smoothing, hairline recovery, evidence-based min-feature cleanup, tiling), palette ink refinement, binary 1-bit screens + 4 px min feature as defaults, 1-bit TIFF screens (G4/LZW), export trapping, rotary preflight (overlap, repeat seams, screen circumference), UI controls | Phase 15 | **Complete locally** (see `QA_REPORT.md §7`) |
| **17–18 (Print-ready PSD & Studio UX)** | Automatic Ink Detection, 300 dpi Output, Print-Ready Photoshop File & Artwork-First Studio (`ADR-017`–`ADR-020`) | Evidence-driven auto ink count; 300 dpi sub-pixel screen edges; one PSD with hard-edged ink layers + one spot channel per screen (paper/position locks, darkest-on-top trap stacking); Studio home with one-drop design creation (default *My Designs* collection, no workspace/project/job forms); four-step design workspace (Artwork → Colours → Screens → Export) with export presets, auto print check and auto download; Collections naming; calm light visual system | Phase 16 | **Complete locally** (see `QA_REPORT.md §§8–9`) |
| **19 (Complex-design accuracy & retouch editor)** | Fine-Line Accuracy, Artwork Clean-Up Controls & Rotary Retouch Editor (`ADR-021`) | Thin-structure recovery in the spot core (3-ink unmixing, perceptual residuals, JPEG chroma weighting, neighbour-support and off-blend guards); per-run noise clean-up / JPEG repair / edge smoothing / smallest-detail / fine-line controls with a recorded input report; exclusive retouch editor (paint, erase, fill, lasso, pick, clean specks, lock, undo/redo, compare, film view) with migration `20261207_0014`; ink controls with artwork eyedropper, exact hex, lock, merge and remove; print-check freshness after retouching; opacity-capable theme colours | Phase 18 | **Complete locally** (see `QA_REPORT.md §10`) |
| **20 (Print-resolution working screens)** | Smooth Screens from Small Artwork (`ADR-022`) | Separate at the file's own resolution, then rebuild every screen at 2–4× from the anti-aliased edges (auto ~3000 px long side, ≤ 300 dpi for files with a real resolution, ≤ 12 MP) so preview, retouch editor, print check and export share smooth screens; per-run *Screen resolution* control (Auto / Original / 2× / 3× / 4×); print size, print-check thresholds and retouch sizes kept in artwork terms; pre-analysis enhancement and image-first upscaling measured and rejected | Phase 19 | **Complete locally** (see `QA_REPORT.md §11`) |
| **R2** | Production Workflow Expansion (`TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`) | Team review/approval UI, revision diff, TIFF/PSD intake, factory profiles, validated spot channels, repeat inspection/tiling, batch jobs, validated PSD export | Pilot acceptance + R2 customer confirmation | Deferred (R2) |
| **R3** | Advanced Textile Platform (`TS-094`, `TS-120`–`TS-124`) | Colourways & palette libraries, Lab/Delta-E colour management, motif/vectorization, opt-in AI cleanup suggestions, automation/integrations | R2 + explicit customer scope | Deferred (R3) |

---

## 3. Active Blockers Before Pilot Onboarding

1. **External Customer Inputs (`TS-001..004`, `CONF-05`, `OQ-PROD-04..06`):** Customer sample artwork fixtures + reference separations (`TS-002`, `TS-103`) to extend the ground-truth benchmark with real jobs, engraver confirmation of the 1-bit TIFF settings, target DPI rules (`preflight_target_dpi`), default trap width and screen circumference, and signed-URL TTL (`OQ-SEC-02`) remain to be confirmed at pilot kickoff.
2. **Staging Browser & Infra Gate (`TS-104`, `OQ-SEC-03..06`, `OQ-TECH-04`):** Install/run Playwright live Chromium E2E checks, Redis/worker broker (if moving beyond single-node FastAPI `BackgroundTasks`), and Supabase Storage/DB backup restore drills before customer data onboarding.

---

## 4. Test & Verification Status (Phases 14–16)

- **Phase 24 (2026-12-08): chosen number of screens, stair-free curves, *Smooth edges* tool, shape selections** (`ADR-026`). Measured results: `QA_REPORT.md §15`.
  - Number of screens: *Auto* (every distinct ink, as before) or *Set number* (type 2–24; Enter or *Separate N* gives exactly N inks). A status line says which applies.
  - Stair-free enlargement:
    - 300 dpi exports of artwork without a saved resolution no longer turn one-pixel outline wobble into 4-pixel steps;
    - each screen is smoothed by 0.8 source px before resampling, and hairlines get only light smoothing with their centres pinned;
    - 4× ground truth: accuracy 97.69 → **97.73 %**, edge accuracy 87.56 → **87.93 %**, hairline continuity 78.45 → 77.25 %;
    - separation unchanged (97.00 %, mIoU 0.801).
  - Live 109 MP export with the final code: 164 s, every check passed (hard spot channels, one screen per pixel, layers equal channels, TIFFs equal channels). Before/after crops of the real PSD show smoother outlines and stems, with veins and dots kept.
  - Retouch:
    - *Smooth edges* (`S`): brush or whole screen, Light / Medium / Strong, active screen or all screens, *Keep fine lines and dots*. Undo, redo and replay; migration `20261208_0015`.
    - Rectangle and ellipse selections in the lasso.
    - Pixel blocks drawn only from 600–800 % zoom.
  - Bugs fixed:
    - edit API answered 500 on missing or mistyped settings (26 of 400 fuzz requests); now 400 `INVALID_EDIT_PARAMETERS`;
    - *Strong* smoothing refused on 4× screens;
    - ellipse extremes inside the drag box;
    - red status after going back to *Auto*;
    - unclear smooth history text.
  - Backend `pytest` (full suite): **230 passed, 1 failed**; an earlier full run had 231 passed. The failure is the palette wall-clock test (4.96–5.20 s against a 5.0 s budget), on code this phase does not touch. After the last small changes, the affected suites passed again (smooth, editor API, resampler, rotary tools: 47 passed).
  - Frontend:
    - `tsc` 0 errors, `eslint` clean;
    - `vitest` **18 files / 101 tests**: all passed in 2 of 3 idle runs. The third had 1 failure in an existing Studio test, a rendering race in the test setup that passes on rerun;
    - real Chrome journey from upload to download with 0 console errors.
  - `mypy` strict clean, `ruff` clean on `app`, `tests` and `engines`.
- **Phase 23 (2026-12-08): pilot hand-off QA — reliable large exports, finer retouch controls, API hardening** (`ADR-025`). Measured results: `QA_REPORT.md §14`.
  - Demo bug fixed: a 109 MP Photoshop export (artwork without a saved resolution, assumed 72 dpi) took 7 minutes or more, and its late automatic download was blocked by the browser. Now:
    - it builds in about 2.6 minutes;
    - the output size is shown before the click, with an *Artwork resolution* control;
    - progress shows stages, and a running export survives a reload with no duplicates;
    - *Download* is a real pre-signed link. Verified in Chrome with real clicks: the 188 MB file's SHA-256 matches the server's.
  - Retouch: *Line weight* (thicken or thin by 1–5 px, keeping line centres), *Paint over* (change only one screen or bare fabric), straight-line lasso, Shift+click straight strokes.
  - Bugs fixed: 500 on downloading files with non-Latin names; 500 on malformed download tokens; a lost stored file answering "200 OK" then breaking (and being logged as downloaded); timestamps without a timezone (timer off by 5½ hours in IST); 9 old `ruff` errors.
  - Security: browser hardening headers on every API response, `.env.*` ignored, secret scan clean. A 16,560-request fuzz over all 91 routes gave 0 server errors. Open: PostCSS advisories inside Next.js 15 (build-time only; needs Next 16).
  - Accuracy unchanged:
    - benchmark 97.00 % pixel accuracy, mIoU 0.801, ink count right on 8/8 cases;
    - live 16-ink check: every layer at ≥ 50 % equals its spot channel, no overlaps, and every TIFF equals its spot channel.
  - Backend `pytest`: **210 passed, 0 failed**. Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **16 files / 87 tests passed**. `mypy` strict and `ruff` clean.
- **Phase 22 (2026-12-08): smooth edges on the Photoshop layers, exact screens in the channels** (`ADR-024`). Measured results: `QA_REPORT.md §13`.
  - Print-ready PSD layers are anti-aliased along a smoothed outline (σ 1.5 px). Each layer at alpha ≥ 128 is exactly its screen. Spot channels and TIFFs are unchanged, byte for byte.
  - Only staircase steps are smoothed. Real corners, dots up to 7 px across, lines under about 6 px and gaps under about 4 px keep hard edges.
  - On the reported design: 2.1 % of composite pixels change, all on outlines. The layer stack equals the stored composite. The PSD is 14.7 → 14.3 MB, and building it takes 7 → 15 s.
  - New option: `ExportCreate.psd_soft_layer_edges` (default `true`; `false` gives the previous hard layers). It is recorded in the manifest.
  - Tests: `test_print_ready_psd.py` has 3 new tests (exact screens, no fringe, fine detail, trapping), and `test_export_api.py` was updated.
    - Backend `pytest`: **181 passed, 1 failed**. The failure is `test_palette_engine.py::test_high_resolution_multi_colour_exact_rejected_and_quantized_fast`, a wall-clock budget (5.1–5.6 s against 5.0 s) on palette code this phase does not touch. It passed in the previous full run.
    - Frontend: `tsc` 0 errors, `eslint` clean, `vitest` 81/81.
    - `mypy` strict and `ruff` clean.
- **Phase 21 (2026-12-08): QA pass — cleaner rebuilt screens, print-size speck check, Studio progress, hints on every control** (`ADR-023`). Measured results: `QA_REPORT.md §12`.
  - Backend `pytest` (full suite): **179 passed, 0 failed**. The two `test_deployment_readiness.py` tests that needed real keys in the shell environment now pass anywhere.
  - Rebuilt screens: with unchanged accuracy (96.83 %, mIoU 0.822 at 3× with true inks), islands fell 575 → **253** and pinholes 147 → **32**. On the reported design in the live app, specks ≤ 18 px fell 1,553 → **418**.
  - Print check judges specks by printed size (about 0.12 mm) and reports them in one note.
  - `GET /jobs` returns `progress` and accepts `?progress=`. Design cards and filters follow it.
  - Bugs fixed: quick double undo in the retouch editor, Pro tools unnamed on mobile, duplicate Pro tools link, export trapping width not explained, environment-dependent deployment tests, `mypy` failure in `artwork_inspector.py`, deprecated Pillow `mode=` calls.
  - Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **15 files / 81 tests passed**. `mypy` strict clean, `ruff` clean on changed files.
- **Phase 20 (2026-12-08): print-resolution working screens for small artwork** (`ADR-022`). Measured results: `QA_REPORT.md §11`.
  - Backend `pytest` (full suite): **175 passed / 2 failed**. The 2 failures are the pre-existing `test_deployment_readiness.py` ones, which need a real root `.env`.
  - New suite: `test_working_resolution.py` (scale policy, print size kept at export, ground-truth gain, API journey from upload to a 300 dpi TIFF). Updated: `studio-tools.test.tsx`.
  - Benchmark at print resolution (3× ground truth, true inks): pixel accuracy 95.63 % → **96.83 %**, mean IoU 0.775 → **0.822**, worst-screen IoU 0.511 → **0.564**.
  - `mypy` strict: clean apart from the 2 pre-existing `artwork_inspector.py` errors. `ruff check` and `ruff format`: clean on all changed Python files.
  - Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **15 files / 76 tests passed**.
  - Real-browser journey on the reported 736×1104 design (0 console errors): auto 3× (2208×3312) screens, 21.9 s separation, brush edit ~1.1 s on the server, 300 dpi PSD 3067×4600 px. Fixed on the way: an editor draft with every edit undone no longer offers to save 0 edits as a new revision.
- **Phase 19 (2026-12-07): complex-design accuracy, clean-up controls and retouch editor** (`ADR-021`). Measured results: `QA_REPORT.md §10`.
  - Backend `pytest` (full suite): **170 passed / 2 failed**. The 2 failures are the pre-existing `test_deployment_readiness.py` ones, which need a real root `.env`.
  - New suite: `test_rotary_editor_tools.py`. Updated: `test_plate_editor_api.py`, `test_rotary_separation_accuracy.py`. Alembic head: `20261207_0014`.
  - Benchmarks:
    - With the true inks given, mean pixel error went from 2.93 % to 2.46 %.
    - On the full automatic path, pixel accuracy went from 96.73 % to 97.00 % and mIoU from 0.775 to 0.801.
    - Worst-screen IoU went from 0.415 to 0.494, and hairline recall from 66.4 % to 73.9 %.
  - `mypy` strict: clean apart from the 2 pre-existing `artwork_inspector.py` errors. `ruff check`: clean on all 35 changed Python files.
  - Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **15 files / 74 tests passed**. New suite: `studio-tools.test.tsx`. The per-test limit is now 15 s (`vitest.config.ts`), because the longest workflow test reached 5.7 s under parallel load.
  - Real-browser journey (headless Chrome, live local stack) with 0 console errors. Retouch edits apply in 0.3–0.9 s, and a 300 dpi Photoshop export after retouching takes 9–10 s.
- **Phase 18 (2026-12-07): print-ready Photoshop file and Studio UX** (`ADR-019`, `ADR-020`). Measured results: `QA_REPORT.md §9`.
  - Backend `pytest` (full suite, ground-truth accuracy tests included): **160 passed / 2 failed**. The 2 failures are the pre-existing `test_deployment_readiness.py` ones; they need a real root `.env` (`SUPABASE_ANON_KEY`), which is deliberately not on disk.
  - New suite: `test_print_ready_psd.py`. Updated: `test_export_api.py`, `test_precision_separation_engine.py`.
  - Ground-truth accuracy suite: 8/8. Benchmark unchanged: 96.73 % pixel accuracy, mIoU 0.775.
  - `mypy` strict: clean apart from the 2 pre-existing `artwork_inspector.py` errors. `ruff`: clean on all changed files.
  - Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **14 files / 67 tests passed**. New suite: `studio.test.tsx`.
  - Real-browser journey (headless Chrome, live local stack): drop → inks → screens → print check → 300 dpi PSD download in ≈ 35 s and 4 clicks, with 0 console errors.
- **Phase 17 (2026-12-07): automatic ink detection and 300 dpi production output.** `ADR-017` covers evidence-driven ink discovery: `engines/palette/ink_discovery.py`, the spot-core explanation residual, auto-count over-segment-then-prune, and auto count as the UI default. `ADR-018` covers production output resolution: `engines/separation/resolution.py`, anti-aliasing-guided sub-pixel label resampling, export `output_dpi` (default 300) and `source_dpi_override`, and the manifest `output_resolution` section. Measured results: `QA_REPORT.md §8`. Auto-count mIoU went from 0.528 to 0.757 and ink-count error from 26 to 6. With a fixed count, worst-screen IoU went from 0.264 to 0.415. At 300 dpi, edge-band accuracy went from 88.3 % to 95.9 % versus nearest-neighbour. Backend `pytest` **153 passed / 2 failed**: the same 2 pre-existing `test_deployment_readiness.py` failures as Phase 16. New suites: `test_ink_discovery.py` and `test_output_resolution.py`. `mypy` strict: clean apart from the 2 pre-existing `artwork_inspector.py` errors. `ruff`: clean on all changed files. Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **13 files / 58 tests passed**. The full journey was verified against a live local stack (local auth, SQLite): register, upload JPEG, auto palette (8 of 8 inks), separation, preflight, and a 300 dpi ZIP of 3750×2917 1-bit G4 TIFFs.
- **Phase 16 (2026-12-07):** backend `pytest` **141 passed / 2 failed in 404 s** (143 tests). The 2 failures are in `test_deployment_readiness.py` and fail identically on a clean checkout of `HEAD`: the hardened-production fixture sets no `SUPABASE_ANON_KEY`, which `deployment.py` requires. They are unrelated to Phase 16. New suites: `test_rotary_separation_accuracy.py` (ground-truth accuracy guard) and `test_rotary_production.py` (trapping, 1-bit TIFF, repeat/overlap/circumference preflight). `mypy` strict: clean apart from 2 pre-existing errors in `app/services/workspace/artwork_inspector.py`. `ruff`: clean on all Phase 16 files. Frontend: `tsc --noEmit` 0 errors, `next lint` clean, `vitest` **13 files / 58 tests passed**. Ground-truth results: `QA_REPORT.md §7`.

- **Backend Lint & Type-Check:** `ruff` (`All checks passed!` across modified engine/API/migration/script targets and edited tests) and `mypy` (`Success: no issues found in 83 source files`) — **Passing**.
- **Backend Tests (`pytest`):** **`112 passed, 2 warnings` in `108.92s`** across `22` test files (`apps/api/tests/`) including Layered RGB PSD engine/API tests, `test_deployment_readiness.py`, and `test_e2e_critical_journeys.py` — **Passing**.
- **Deployment CLI & Smoke Checks:** `python -m app.core.deployment --check`, `python -m app.services.storage.cleanup` (dry-run), `python apps/api/scripts/verify_backup_restore.py --local-drill` (`alembic_head=20261203_0012`, `21` tables, `0` checksum mismatches), and isolated local `uvicorn` HTTP `/api/v1/health` + `/api/v1/health/ready` checks — **Passing**.
- **Frontend Lint, Type-Check, Tests & Build:** `tsc --noEmit` (`0` errors), `next lint` (`No ESLint warnings or errors`), `vitest` (**`12` files / `50` tests passed** in `11.99s`), and `next build` (`Next.js 15.5.29`, `14/14` routes compiled cleanly with hardened security headers in `next.config.ts`) — **Passing**.
- **Adobe Photoshop Desktop & Live Cloud Staging (`NOT VERIFIED`):** Manual opening of generated `.psd` files in Adobe Photoshop Desktop (`FR-EXP-012`), external staging database migration, live Supabase private storage SSE/RLS verification, Playwright Chromium E2E (`TS-104`), and live remote restore remain unverified until opened in Photoshop Desktop / target environment credentials are supplied (`docs/DEPLOYMENT.md §§4–14`).
- **QA & Deployment Docs:** See [QA_REPORT.md](QA_REPORT.md) and [DEPLOYMENT.md](DEPLOYMENT.md).
