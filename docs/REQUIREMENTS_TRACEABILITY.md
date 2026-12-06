# Textile Studio — Requirements Traceability Matrix

**Baseline Date:** 2026-11-27 (Updated after Phase 2)  
**Source Documents Mapped:**
- `documents/Textile_Studio_SRS_v1.0.md` (`FR-*`, `NFR-*`)
- `documents/Textile_Studio_Feature_Ticket_List_v1.0.md` (`TS-001`–`TS-124`)
- `documents/Textile_Studio_Security_and_Access_Control_v1.0.md` (`SEC-*` / `§15`)

**Current Implementation Status:** Phase 1 (`TS-010`), Phase 2 (Database schema, Alembic `0001`–`0002`, domain ORM models & schemas), Phase 3 (`TS-011`–`TS-013`, `TS-090`, `TS-092`, `TS-093`), Phase 4 UI Shell, Phase 5 (`TS-014`, `TS-020`, `FR-PROJ-001..009`, Alembic `0004`), and **Phase 6 (`TS-021`–`TS-023`, `TS-091`, `FR-UP-001..010` Artwork Upload, Private Storage & Preview, Alembic `0005`) Implemented & Verified**; async colour analysis & separation pipelines remain `Not Started` pending upcoming phases.

---

## 1. Phase Mapping Summary

- **R0 (Discovery):** `TS-001` – `TS-004` (Customer workflow, sample fixtures, export contract, pilot baseline)
- **Phase 1 (Foundation):** `TS-010`, `NFR-MAINT-001..005`
- **Phase 2 (Auth, Tenancy, RBAC & Audit):** `FR-AUTH-001..008`, `FR-ORG-001..005`, `TS-011`–`TS-013`, `TS-090`, `TS-092`, `NFR-SEC-001/002/004`
- **Phase 3 (Dashboard, Projects, Jobs & Upload):** `FR-PROJ-001..009`, `FR-UP-001..010`, `TS-014`, `TS-020`–`TS-023`, `TS-091`, `NFR-SEC-003`, `NFR-REL-002`
- **Phase 4 (Async Pipeline, Colour Analysis & Palettes):** `FR-COL-001..012`, `TS-030`–`TS-035`, `TS-100`, `TS-101`, `NFR-PERF-001..003`, `NFR-UX-005`
- **Phase 5 (Separation Generation, Previews & Workspace Shell):** `FR-SEP-001..011`, `TS-040`–`TS-043`, `NFR-REL-001/003`, `NFR-UX-001..004/007`
- **Phase 6 (Separation Editor & Undo/Redo):** `FR-EDIT-001..015`, `TS-050`–`TS-057`
- **Phase 7 (Preflight, Revisions & Export):** `FR-PF-001..010`, `FR-EXP-001..011`, `FR-REV-001..007`, `TS-060`–`TS-062`, `TS-070`–`TS-074`, `TS-080`, `TS-081`, `NFR-SEC-005`, `NFR-REL-004/005`, `NFR-UX-006`
- **Phase 8 (Pilot QA, Benchmarks & Security Gate):** `TS-102`–`TS-104`, `NFR-PERF-004`, `NFR-SEC-007`, `Security §15.5`
- **Phase 9 (R2 Production Expansion):** `FR-UP-011`, `FR-COL-013`, `FR-EXP-012`, `FR-REV-008..011`, `FR-ORG-006..007`, `TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`
- **Phase 10 (R3 Advanced Platform):** `FR-ORG-008`, `TS-094`, `TS-120`–`TS-124`, `NFR-SEC-006`

---

## 2. Functional Requirements & Feature Ticket Matrix

### 2.1 Discovery & Feasibility (R0 — Prerequisite for Pilot Validation)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **TS-001** | P0 / R0 | Map first customer printing workflow, machine, downstream software & separation rules | R0 (Discovery) | Not Started | Signed-off customer workflow & open-question log |
| **TS-002** | P0 / R0 | Collect 5–10 representative source artworks & approved separated outputs under NDA | R0 (Discovery) | Not Started | Curated confidential fixture inventory + usage terms |
| **TS-003** | P0 / R0 | Confirm first export contract (formats, naming, structure, DPI, polarity if any) | R0 (Discovery) | Not Started | Documented export spec + customer-accepted sample fixture |
| **TS-004** | P0 / R0 | Establish manual preparation baseline & pilot success comparison measures | R0 (Discovery) | Not Started | Recorded baseline timings & reference comparison criteria |

### 2.2 Foundation, Auth, Workspace & Access Control (Phases 1–2)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **TS-010** | P0 / R1 | Web & backend application foundation, routing, API client, global error/loading/404, lint/build | Phase 1 | **Implemented (Phase 1)** | Verified: `ruff`, `mypy`, `pytest` (9 passed), `next lint`, `prettier`, `tsc --noEmit`, `next build`, `vitest` (3 passed), live server smoke check |
| **FR-AUTH-001..002 / TS-011** | P0 / R1 | Secure user authentication, duplicate submit prevention, safe errors, logout session invalidation | Phase 3 | **Implemented (Phase 3)** | Verified: `test_auth_and_supabase.py` & `auth.test.tsx` (login/register/refresh/logout, duplicate click guard, rate limits) |
| **FR-AUTH-003..005 / TS-012** | P0 / R1 | Load user profile & org memberships; display/switch active org; clear cached org state on switch | Phase 3 | **Implemented (Phase 3)** | Verified: `/api/v1/me`, `/organizations/select`, `AuthProvider` state reset & `workspaceRevision` invalidation |
| **FR-AUTH-006..008 / TS-013** | P0 / R1 | Role-aware UI + backend RBAC across 5 roles; expired session clear; block self-role elevation | Phase 3 | **Implemented (Phase 3)** | Verified: `test_rbac_and_isolation.py` (5-role matrix, self-role block, immediate revocation) & `auth.test.tsx` |
| **FR-ORG-001..003 / TS-090** | P0 / R1 | Tenant isolation at DB, API & storage layers; private-by-default assets | Phase 3 | **Implemented (Phase 3)** | Verified: composite tenant FKs, RLS `0003`, & cross-org read/write denial tests (`403`) |
| **FR-ORG-004..005 / TS-092** | P0 / R1 | Immutable audit events (actor, org, action, target, timestamp) for critical operations without secrets | Phase 3 | **Implemented (Phase 3)** | Verified: `record_audit_event`, `/audit-events`, secret redaction & RBAC tests |

### 2.3 Dashboard, Projects, Jobs & Artwork Intake (Phase 3)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **FR-PROJ-009 / TS-014** | P0–P1 / R1 | Dashboard with recent jobs, New Job/Project CTA, status summary, search/filter, loading/empty/error states | Phase 5 (Projects/Jobs) | **Implemented (Phase 5)** | Verified: `test_projects_jobs_activity.py` & `projects-jobs.test.tsx` (real dashboard summaries, empty state, error retry, activity tab) |
| **FR-PROJ-001..008 / TS-020** | P0 / R1 | Create & reopen projects/jobs; customer reference; status lifecycle (`Draft`..`Archived`); asset links | Phase 5 (Projects/Jobs) | **Implemented (Phase 5)** | Verified: `test_projects_jobs_activity.py` & `projects-jobs.test.tsx` (CRUD, search/sort/pagination, status transition validation, RBAC, org isolation, activity trail) |
| **FR-UP-001..005 / TS-021 / TS-091** | P0 / R1 | PNG/JPEG upload (picker + drag/drop), magic-byte signature, provisional size/pixel limits (`50 MB`, `100 MP`, `20,000 px`), progress/cancel, safe errors | Phase 6 | **Implemented (Phase 6)** | Verified: `test_artwork_upload_and_storage.py` & `artwork-upload.test.tsx` (spoofed extension, corrupt bytes, oversized 413, pixel bomb, path traversal, progress/cancel) |
| **FR-UP-006..007 / TS-022** | P0 / R1 | Extract & display filename, file size, width, height, pixel count, colour mode, alpha, DPI metadata, checksum | Phase 6 | **Implemented (Phase 6)** | Verified: `test_artwork_upload_and_storage.py` & `artwork-upload.test.tsx` on RGB/RGBA PNG & JPEG with DPI fixtures |
| **FR-UP-008..010 / TS-023** | P0 / R1 | Preserve immutable original artwork + SHA-256 checksum; link derived preview (`source_preview`) cleanly with recovery; tenant-isolated access | Phase 6 | **Implemented (Phase 6)** | Verified: `test_artwork_upload_and_storage.py` (bit-for-bit original intact across preview failure/recovery & replace/remove, cross-org denied) |

### 2.4 Async Pipeline, Colour Analysis & Palettes (Phase 7)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **TS-100 / TS-101** | P0 / R1 | Async task dispatcher & execution for analysis; `ProcessingRun` states (`queued`/`running`/`succeeded`/`failed`), progress, safe retry, idempotency | Phase 7 | **Implemented (Phase 7)** | Verified: `test_analysis_and_palette_api.py` (queued -> succeeded transition, idempotency key, failed state preservation, retry count & recovery) |
| **FR-COL-001..004 / TS-030 / TS-031** | P0 / R1 | Trigger colour analysis; generate palette with swatches, IDs, HEX/RGB, pixel & % coverage, algorithm version & reproducibility params | Phase 7 | **Implemented (Phase 7)** | Verified: `test_palette_engine.py` (deterministic fixtures, alpha exclusion toggle, exact coverage math) & `palette-analysis.test.tsx` |
| **FR-COL-009..010 / TS-032** | P0 / R1 | Exact colour extraction preserving original values without silent quantization; safe rejection when exceeding configurable limit (`256`) | Phase 7 | **Implemented (Phase 7)** | Verified: `test_palette_engine.py` & `test_analysis_and_palette_api.py` (flat tri-colour PNG, 1:1 RGB/HEX, `EXACT_COLOUR_LIMIT_EXCEEDED` failure) |
| **FR-COL-011..012 / TS-033** | P0 / R1 | User-controlled palette reduction/quantization (`2..64` colours); explicit pixel-change notice & non-ink disclaimer; original preserved untouched | Phase 7 | **Implemented (Phase 7)** | Verified: deterministic median-cut + weighted k-means gradient tests (`test_palette_engine.py`), locked colour retention, UI warning disclosure (`palette-analysis.test.tsx`) |
| **FR-COL-005..008 / TS-034 / TS-035** | P0 / R1 | Rename palette/swatch, edit HEX/RGB (synchronized & lock-guarded), select/deselect, merge/remove with confirmation, reorder, confirm palette | Phase 7 | **Implemented (Phase 7)** | Verified: `test_analysis_and_palette_api.py` (mutation API, coverage recalculation, lock conflicts, RBAC, org isolation, SHA-256 immutability) & `palette-analysis.test.tsx` |

### 2.5 Separation Generation, Previews & Workspace Shell (Phase 8 / Target Phase 5)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **FR-SEP-001..003 / FR-SEP-007..011 / TS-040** | P0 / R1 | Generate 1 aligned mask/plate per selected colour; shared dimensions/origin; record algorithm version & settings | Phase 8 | **Implemented (Local Verified)** | `test_separation_engine.py`, `test_separation_api.py`, `test_e2e_critical_journeys.py` |
| **FR-SEP-004 / TS-041** | P0 / R1 | Reconstruct composite preview from plate masks + palette metadata & visibility state | Phase 8 | **Implemented (Local Verified)** | `test_separation_engine.py`, `test_composite_quality_regression.py` |
| **FR-SEP-005..006 / TS-042** | P0 / R1 | Individual plate preview, plate switching without context loss, pixel inspection | Phase 8 | **Implemented (Local Verified)** | `separation-panel.test.tsx`, `test_separation_api.py` |
| **FR-EDIT-001 / TS-043** | P0 / R1 | Three-column Separation Workspace shell (tools+plates left, canvas center, inspector right, top/bottom bars) | Phase 9 | **Implemented (Local Verified)** | `plate-editor.test.tsx`, `a11y-and-responsive.test.tsx` |

### 2.6 Separation Editor & Operation History (Phase 9 / Target Phase 6)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **FR-EDIT-002 / FR-EDIT-013 / TS-050** | P0 / R1 | Zoom, pan, fit-to-screen, pixel-level inspection, checkerboard/configurable transparent background | Phase 9 | **Implemented (Local Verified)** | `plate-editor.test.tsx`, `a11y-and-responsive.test.tsx` |
| **FR-EDIT-003 / TS-051** | P0 / R1 | Brush & eraser tools with adjustable size; server-confirmed pixel updates | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_engine.py`, `test_plate_editor_api.py`, `plate-editor.test.tsx` |
| **FR-EDIT-004 / TS-052** | P0 / R1 | Region fill & connected-region selection (`connected_components`) with alignment preserved | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_engine.py`, `test_plate_editor_api.py` |
| **FR-EDIT-005..006 / TS-053** | P0 / R1 | Merge selected plates & split plate/colour via defined engine operation with destructive confirmation | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_engine.py`, `test_plate_editor_api.py` |
| **FR-EDIT-007 / TS-054** | P0 / R1 | Recolour / reassign selected region to another target plate/colour | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_engine.py`, `test_plate_editor_api.py` |
| **FR-EDIT-008..009 / TS-055 / TS-056** | P0 / R1 | Rename plate & edit swatch metadata; separate active edit plate from visibility toggle & isolation view | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_api.py`, `plate-editor.test.tsx` |
| **FR-EDIT-010..015 / TS-057** | P0 / R1 | Authoritative undo/redo stack (`EditOperation` + snapshots); pending/fail states; immutable source | Phase 9 | **Implemented (Local Verified)** | `test_plate_editor_engine.py`, `test_plate_editor_api.py`, `plate-editor.test.tsx` |

### 2.7 Preflight, Revisions & Export Pipeline (Phases 10–12 / Target Phase 7)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **FR-PF-001..006 / TS-060** | P0 / R1 | Check plate dimensions, alignment/origin, empty plates, unexpected colours/missing palette, optional DPI/size, tiny isolated regions/holes | Phase 10 | **Implemented (Local Verified)** | `test_export_engine.py`, `test_export_api.py` (`PREFLIGHT_TARGET_DPI` optional until confirmed) |
| **FR-PF-007..010 / TS-061 / TS-062** | P0 / R1 | Preflight report UI (severity grouping, plate deep-links, rerun, non-certification notice) & export blocking gate | Phase 10 | **Implemented (Local Verified)** | `test_export_api.py`, `export-panel.test.tsx` |
| **FR-EXP-001 / TS-070** | P0 / R1 | Export aligned individual PNG plates linked to exact revision | Phase 11 | **Implemented (Local Verified)** | `test_export_engine.py`, `test_export_api.py` |
| **FR-EXP-002 / FR-EXP-011 / TS-071** | P0 / R1 | Configurable TIFF plate export (pending confirmed contract); no unvalidated "machine-ready positive" labels | Phase 11 | **Gated (`ENABLE_TIFF_EXPORT=false`)** | Gated until `CONF-05` / `OQ-PROD-04` contract confirmation; disabled gate verified in tests |
| **FR-EXP-003..005 / TS-072 / TS-073** | P0 / R1 | Async ZIP package (plates + composite + JSON/CSV manifests with job, revision, palette, dims, DPI, algo version, no secrets/paths) | Phase 11 | **Implemented (Local Verified)** | `test_export_engine.py`, `test_export_api.py`, `test_e2e_critical_journeys.py` |
| **FR-EXP-006..010 / TS-074** | P0 / R1 | Export queued/running/completed/failed states; authorized download via expiring private flow + audit log | Phase 11 | **Implemented (Local Verified)** | `test_export_api.py`, `export-panel.test.tsx` |
| **FR-REV-001..007 / TS-080 / TS-081** | P0 / R1 | Save/reopen revisions; `Saved/Unsaved/Saving/Save Failed` states; revision history; protect approved revisions | Phase 12 | **Implemented (Local Verified)** | `test_revisions_and_history_api.py`, `revision-history-panel.test.tsx` |

### 2.8 Pilot QA, Benchmarks, Security Gate & Deployment Readiness (Phases 13–15 / Target Phase 8)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **TS-102 / NFR-PERF-004** | P0 / R1 | Benchmark upload, analysis, separation, edit & export on representative large artwork; document safe limits | Phase 14 | **Complete (Synthetic Benchmarks)** | `scripts/benchmark_pipeline.py` + `docs/QA_REPORT.md` |
| **TS-103** | P0 / R1 | Compare generated plates against customer-approved reference separations (IoU, pixel agreement, alignment) | Phase 14+ | **Blocked on External Fixtures (`TS-002`)** | Synthetic 10-class regression passes; real NDA customer fixtures pending |
| **TS-104 / Security §15.5** | P0 / R1 | End-to-end MVP workflow + cross-tenant + RBAC + upload security + deployment readiness + downstream validation | Phases 13–15 | **Backend & Vitest Verified; Live Browser/Staging Pending** | `test_e2e_critical_journeys.py`, `test_deployment_readiness.py`, `a11y-and-responsive.test.tsx`, `docs/DEPLOYMENT.md`; Playwright & live staging remain pending |

### 2.9 Deferred Releases — R2 (Phase 9) & R3 (Phase 10)

| Ticket / Req ID | Priority / Rel | Description | Target Phase | Status | Required Verification / Test |
|---|---|---|---|---|---|
| **FR-REV-008..011 / TS-082 / TS-083 / TS-084 / TS-114** | P1 / R2 | Revision diff, submit for review, reviewer approve/reject with notes, self-approval policy enforcement | Phase 9 (or R1 if confirmed) | Not Started | Workflow state-machine, role-gated approval & self-approval policy tests |
| **FR-ORG-006..007 / TS-093** | P1 / R2 | Owner/Admin member invitation, removal, role change UI, immediate access revocation | Phase 9 | Not Started | Member lifecycle tests verifying revoked member immediately loses API/asset access |
| **FR-UP-011** | P1 / R2 | TIFF and PSD artwork input after format-specific decoding & safety validation | Phase 9 | Not Started | TIFF/PSD parser boundary, layer/colour-mode & resource-limit security tests |
| **FR-COL-013** | P1 / R2 | Manual palette entry / swatch import (ASE/CSV/custom) | Phase 9 | Not Started | Palette import parser & validation tests |
| **TS-110** | P1 / R2 | Validated factory/machine profiles (versioned, owner/approver, explicit settings preview) | Phase 9 | Not Started | Profile versioning tests verifying historical exports are unaffected by profile edits |
| **TS-111** | P1 / R2 | Validated spot-channel workflow (channel names, order, validated trapping/underbase/polarity) | Phase 9 | Not Started | Channel ordering & downstream RIP/Photoshop verification tests |
| **TS-112** | P1 / R2 | Repeat inspection, seam continuity warnings & tiled preview | Phase 9 | Not Started | Edge-seam synthetic fixture & repeat tiling accuracy tests |
| **TS-113** | P1 / R2 | Batch job processing with per-item status & isolated retry | Phase 9 | Not Started | Multi-job batch orchestration & partial-failure isolation tests |
| **FR-EXP-012** | P1–P2 / R2 | Layered PSD & multichannel PSD exporters validated in target Photoshop/RIP versions | R2 (`psd_layered` local) | **Layered RGB PSD (`psd_layered`) Implemented Locally; Multichannel (`psd_multichannel`) Deferred** | `test_export_engine.py`, `test_export_api.py`, `export-panel.test.tsx`; Adobe Photoshop Desktop manual inspection pending |
| **FR-ORG-008 / TS-094 / NFR-SEC-006** | P2 / R3 | Explicit organization-level AI artwork training opt-in/withdrawal & audit; hidden while no AI training exists | Phase 10 | Not Started | Default-disabled enforcement test & consent audit trail test |
| **TS-120..124** | P2 / R3 | Colourways & palette libraries, Lab/Delta-E matching, motif/vectorization, AI cleanup suggestions, workflow integrations | Phase 10 | Not Started | Per-feature specifications, customer validation fixtures, non-authoritative AI suggestion tests |

---

## 3. Non-Functional Requirements Mapping

| NFR ID | Requirement Summary | Target Phase(s) | Verification Approach |
|---|---|---|---|
| **NFR-SEC-001 / 002** | Confidential customer assets; DB & storage tenant isolation | Phases 1, 2, 3, 7, 8 | Cross-tenant IDOR & direct storage access tests |
| **NFR-SEC-003** | Upload signature, integrity, size & dimension limits | Phase 3, 8 | Malformed/spoofed/oversized upload suite |
| **NFR-SEC-004** | No secrets, signed URLs, or artwork contents in logs | Phases 1–8 | **Baseline Implemented (Phase 1)** — `RedactionFilter` tested in `test_errors_and_logging.py` |
| **NFR-SEC-005** | Authorized, short-lived signed download URLs | Phase 7, 8 | Signed link TTL expiry & permission-revocation tests |
| **NFR-SEC-006** | No AI model training without explicit opt-in | Phases 1–10 | Policy enforcement; no training pipelines or fake toggles in R1 |
| **NFR-SEC-007** | Retention, deletion, backup & recovery policies before prod onboarding | Phase 15 | **Runbook & Local Drill Ready** — `docs/DEPLOYMENT.md §§9–10`, `cleanup.py`, `verify_backup_restore.py --local-drill`; live cloud restore & `OQ-SEC-03` retention SLA pending |
| **NFR-REL-001 / 002** | Immutable source artwork; failed tasks never corrupt source or approved revisions | Phases 3–8 | Failure-injection tests during analysis, edit & export |
| **NFR-REL-003** | Identical canvas dimensions and pixel alignment across all plates | Phases 5, 6, 7 | Automated plate-geometry invariant assertions & preflight checks |
| **NFR-REL-004 / 005** | Full source/revision/algorithm/settings traceability; safe errors & retry | Phases 4–7 | Metadata lineage audit & safe error response schema tests |
| **NFR-PERF-001..004** | Async processing, responsive UI, progress/indeterminate indicators, representative benchmarks | Phases 4, 5, 7, 14 | Worker offload checks + `scripts/benchmark_pipeline.py` (`docs/QA_REPORT.md`) |
| **NFR-UX-001..007** | Desktop-first workspace, tablet drawers, mobile preview/review, all UI states, exact vs quantized clarity, non-certification copy, keyboard/a11y | Phases 4–14 | **Vitest Verified (Phase 14)** — `design-system.test.tsx`, `a11y-and-responsive.test.tsx`, `44px` touch targets, `Dialog`/drawer focus restoration; live Chromium Playwright (`TS-104`) pending |
| **NFR-MAINT-001..005** | Typed API client boundary, decoupled `engines/`, stable IDs & structured errors, automated testability, modular monolith | Phases 1–8 | **Baseline Implemented (Phase 1)** — `api-client.ts`, `errors.py`, `pyproject.toml`, `vitest`/`pytest` |
