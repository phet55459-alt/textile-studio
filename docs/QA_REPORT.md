# Textile Studio — Phase 14 QA, Performance, Accessibility & Release Reliability Report

**Report Date:** 2026-12-03  
**Phase Covered:** Phase 14 — QA, Performance, Accessibility, and Release Reliability (`NFR-SEC-001..007`, `NFR-PERF-001..004`, `NFR-UX-001..007`, `Security §15.5`)  
**Migration Head Observed:** `20261202_0011_phase12_audit_actions`

---

## 1. Executive Summary

Phase 14 completed verification, edge-case hardening, memory profiling and optimization, background-task stall recovery, accessibility/responsive fixes, and automated test expansion across backend (`apps/api`, `engines/`) and frontend (`apps/web`). No major product features were added.

All automated checks executed after the final source edits pass with **0 failures**:
- **Backend Lint (`ruff`):** Passed on all `apps/api/app`, `engines/palette`, `engines/separation/{engine,exporter,preflight}`, `apps/api/scripts/benchmark_pipeline.py`, and Phase 12–14 API test files.
- **Backend Type Check (`mypy` strict):** `Success: no issues found in 79 source files`.
- **Backend Tests (`pytest`):** `100 passed, 2 warnings in 97.93s` across `21` test files (`apps/api/tests/test_*.py`), including `test_e2e_critical_journeys.py`.
- **Frontend Type Check (`tsc --noEmit`):** `0` errors.
- **Frontend Lint (`next lint`):** `✔ No ESLint warnings or errors`.
- **Frontend Tests (`vitest`):** `12` test files / `49` tests passed (`11.17s`), including `tests/a11y-and-responsive.test.tsx`.
- **Frontend Production Build (`next build`):** `14/14` routes compiled cleanly (`Next.js 15.5.29`, shared first-load JS `103 kB`).

---

## 2. Test Coverage & Verification Results

### 2.1 Critical User Journeys & Failure/Retry Suites (`pytest` + `vitest`)
| Journey / Domain | Verified Coverage | Test Files |
|---|---|---|
| Login, CSRF, Session Rotation, Workspace Switch | Auth login, cookie + CSRF enforcement, refresh rotation, logout revocation, Supabase JWT path | `test_auth_and_supabase.py`, `auth.test.tsx`, `test_e2e_critical_journeys.py` |
| Project & Job Creation | Tenant-scoped CRUD, search/filter/pagination, status transition guards, activity trail | `test_projects_jobs_activity.py`, `projects-jobs.test.tsx`, `test_e2e_critical_journeys.py` |
| Artwork Upload, Validation & Preview Recovery | PNG/JPEG magic bytes, path traversal block, 50 MB / 100 MP / 20,000 px guards, preview failure retry, immutable original SHA-256 | `test_artwork_upload_and_storage.py`, `artwork-upload.test.tsx`, `test_e2e_critical_journeys.py` |
| Colour Analysis & Palette Confirmation | Exact (`<=256` cap + overflow error) and Quantized deterministic extraction, swatch edit/merge/reorder/lock/confirm | `test_palette_engine.py`, `test_analysis_and_palette_api.py`, `palette-analysis.test.tsx`, `test_e2e_critical_journeys.py` |
| Separation Plates & Composite Integrity | Deterministic binary masks, shared `(width, height)` & `(0, 0)` origin, composite validation, cancellation & retry | `test_separation_engine.py`, `test_separation_api.py`, `test_composite_quality_regression.py`, `separation-panel.test.tsx` |
| Plate Editing, Undo/Redo & Revision History | Brush/erase/fill/connected-region/merge/split/swatch edits, working-draft isolation, snapshot replay, non-destructive save & restore | `test_plate_editor_engine.py`, `test_plate_editor_api.py`, `test_revisions_and_history_api.py`, `plate-editor.test.tsx`, `revision-history-panel.test.tsx` |
| Preflight, Export & Signed Download | Structural preflight checks & dirty-draft blocking, disabled TIFF/PSD gates, async ZIP bundle + JSON/CSV manifests + archive verification, expiring signed downloads & tampered token denial (`401/403`) | `test_export_engine.py`, `test_export_api.py`, `export-panel.test.tsx`, `test_e2e_critical_journeys.py` |
| Admin, RBAC & Cross-Tenant Isolation | 5-role permission matrix, Viewer read-only enforcement, member invite/removal revocation, cross-org denial, rate limiting, secret-free paginated audit logs | `test_rbac_and_isolation.py`, `test_admin_security_and_audit_hardening.py`, `admin-audit-settings.test.tsx`, `test_e2e_critical_journeys.py` |

### 2.2 Oversized Inputs & Stale Background Task Recovery
- **Synchronous & Upload Bounds Enforced (`app/core/config.py`, `artwork_inspector.py`, `analysis_service.py`, `schemas/separation.py`):**
  - `MAX_UPLOAD_SIZE_MB=50` -> HTTP `413` (`FILE_TOO_LARGE`).
  - `MAX_IMAGE_PIXELS=100_000_000` -> HTTP `400` (`IMAGE_TOO_LARGE_PIXELS` / `ARTWORK_OUT_OF_BOUNDS`).
  - `MAX_IMAGE_DIMENSION_PX=20_000` -> HTTP `400` (`IMAGE_TOO_LARGE_DIMENSIONS` / `ARTWORK_OUT_OF_BOUNDS`).
  - `ANALYSIS_MAX_EXACT_COLOURS=256` -> background failure `EXACT_COLOUR_LIMIT_EXCEEDED` cleanly guiding quantized mode.
  - `MAX_STROKE_POINTS=4096` & max `256 KB` edit payload (`PlateEditApplyRequest`) -> HTTP `422` (`VALIDATION_ERROR`).
- **Stale Background Task Watchdog (`app/services/tasks/reconciliation.py`):**
  - Added configurable `STALE_TASK_TIMEOUT_SECONDS=1800` (`1..86400`).
  - Invoked on analysis, separation, and export status/retry reads (`get_job_analysis_state`, `get_processing_run`, `retry_analysis_run`, `get_job_separation_state`, `retry_separation_run`, `get_job_export_state`, `get_export_detail`, `retry_failed_export`).
  - Orphaned `queued` or `running` `ProcessingRun` and `Export` records exceeding the timeout cleanly transition to `failed` (`TASK_TIMEOUT`), emit immutable `SYSTEM`/`FAILURE` audit events, and become immediately retryable (verified in `test_stale_background_tasks_recover_cleanly_and_retry_succeeds`).

---

## 3. Representative Performance & Memory Benchmarks

Measured locally using `.venv\Scripts\python.exe apps/api/scripts/benchmark_pipeline.py` on deterministic synthetic multi-colour textile PNGs (`tracemalloc` measures Python + NumPy heap allocations; `libvips` native C buffers are bounded outside Python `tracemalloc` via explicit cleanup and sequential encoding).

### 3.1 Memory Optimization Changes Applied
1. **`engines/palette/analyzer.py`:** Replaced 3-band simultaneous `uint32` RGB bit-packing (`~380 MB` peak at 16.78 MP) with single-array in-place bit shifts, dropped unused `np.ones(..., float64)` allocations when alpha-fringe downweighting is inactive, used in-place `cv2.subtract`, freed intermediate morphology/inverse buffers (`del`) sequentially before `spot_px_w` allocation, and released temporary buffers in `_count_unique_rgb_fast`.
2. **`engines/palette/validator.py`:** Eliminated full-canvas `expected_rgb` (`(H, W, 3)` `uint8`) allocation during composite validation and switched `vis_packed` to in-place `uint32` channel packing.
3. **`engines/separation/engine.py`:** Used compact `int8`/`int16` `label_map` dtype when `len(plates) <= 127` / `32767` (reducing 16.78 MP label map from `67 MB` to `16.7 MB`), passed zero-copy contiguous `.data` memoryviews into `pyvips`, freed source RGB/alpha/unmatted arrays prior to mask encoding, and reused reconstructed `comp_rgba_arr` directly for validation via `_reconstruct_composite_array_and_png` instead of encoding and re-decoding the composite PNG.
4. **`engines/separation/exporter.py`:** Eliminated duplicate PNG decoding and double Pillow/PyVips PNG re-encoding per plate inside `PngPlatesExportAdapter` & `CompositePreviewExportAdapter` (single decode per mask + direct single-pass DPI-aware save with cleanup), and validated PNG deliverables via header dimension check + `Image.verify()` rather than decoding uncompressed `(H, W, 4)` rasters in `_validate_deliverables_and_archive`.

### 3.2 Benchmark Results (Before vs After Optimization)

| Image Size (Pixels) | Stage | Before Time (ms) | After Time (ms) | Before Peak Python Heap (MB) | After Peak Python Heap (MB) | Peak Heap Reduction |
|---|---|---:|---:|---:|---:|---:|
| **512x512** (0.26 MP) | Inspect + Thumb | 9.00 + 19.55 | 13.48 + 27.50 | 0.03 + 0.08 | 0.03 + 0.08 | Baseline minimal |
| **512x512** (0.26 MP) | Colour Analysis | 109.25 | 127.52 | 15.26 | 9.26 | **-39.3%** |
| **512x512** (0.26 MP) | Separation (8 plates) | 119.76 | 94.28 | 12.57 | 9.50 | **-24.4%** |
| **512x512** (0.26 MP) | Export ZIP Bundle | 271.00 | 220.94 | 3.09 | 2.22 | **-28.2%** |
| **2048x2048** (4.19 MP) | Inspect + Thumb | 16.14 + 42.46 | 20.78 + 52.22 | 0.08 + 0.06 | 0.08 + 0.06 | Baseline minimal |
| **2048x2048** (4.19 MP) | Colour Analysis | 642.28 | 700.32 | 244.01 | 148.01 | **-39.3%** |
| **2048x2048** (4.19 MP) | Separation (8 plates) | 1417.69 | 1191.43 | 200.36 | 152.00 | **-24.1%** |
| **2048x2048** (4.19 MP) | Export ZIP Bundle | 2651.48 | 2379.02 | 48.49 | 34.44 | **-29.0%** |
| **4096x4096** (16.78 MP) | Inspect + Thumb | 34.90 + 106.40 | 38.47 + 115.66 | 0.14 + 0.11 | 0.14 + 0.11 | Baseline minimal |
| **4096x4096** (16.78 MP) | Colour Analysis | 2804.06 | 2599.42 | 976.01 | 592.01 | **-39.3%** |
| **4096x4096** (16.78 MP) | Separation (8 plates) | 6476.03 | 4971.82 | 801.10 | 608.00 | **-24.1%** |
| **4096x4096** (16.78 MP) | Export ZIP Bundle | 9695.88 | 9075.33 | 193.41 | 137.25 | **-29.0%** |
| **8000x8000** (64.00 MP) | High-Dim Intake + Thumb (`640px` cap) | 106.52 + 242.59 | 138.09 + 321.18 | 0.14 + 0.01 | 0.14 + 0.01 | Thumbnail `7.7 KB` |

**Recommended Safe Production Worker Sizing:** Given `~608 MB` Python/NumPy heap peak (plus `~200–350 MB` `libvips`/process overhead) per `16.78 MP` job, production worker containers handling concurrent `4K–8K` separations should allocate at least **2 GB RAM per worker concurrency slot** unless `MAX_IMAGE_PIXELS` is tightened below `100 MP`.

---

## 4. Security, Secret Leakage & Tenant Isolation Audit

- **Secret Redaction (`app/core/logging.py`, `test_errors_and_logging.py`, `test_e2e_critical_journeys.py`):**
  - Verified `RedactionFilter` & `redact_text` scrub database URI credentials (`user:pass@`), `Bearer` headers, key/value secrets (`password`, `secret`, `token`, `signature`, `api_key`, `access_key`, `secret_key`, `database_url`, `signed_url`), `record.exc_text`, and URL query-string parameters (`?token=`, `&sig=`, `&signature=`, `&apikey=`, `&x-amz-signature=`, `&x-amz-security-token=`) while leaving innocent URL parameters intact.
  - Verified unhandled exceptions return opaque `500 INTERNAL_ERROR` envelopes without file paths, tracebacks, or secrets.
- **Authorization & Isolation:**
  - Verified across all API endpoints and private asset/export download paths that `organization_id` scoping derives strictly from active membership and RBAC permissions (`ROLE_PERMISSION_MATRIX`), expired/tampered download tokens fail cleanly (`401`/`403`/`404`) with denied audit events, and zero internal `storage_key` fields serialize in API read responses.

---

## 5. Accessibility & Responsive UI Hardening (`NFR-UX-007`, `Frontend Spec §§8–9, §14`)

### 5.1 Defects Found & Fixed
1. **Modal ARIA & Trigger Focus Restoration (`components/ui/dialog.tsx`, `components/app-shell.tsx`):**
   - Added explicit `aria-modal="true"` on `Dialog` and mobile drawer `<dialog>` elements.
   - Added trigger focus save/restore on open/close; fixed a React commit-order race condition in `AppShell` where an `autoFocus` close button inside the drawer stole `document.activeElement` before `useEffect` recorded the opener button.
2. **Minimum Touch Target Compliance (`>= 44px`):**
   - Upgraded `Button` `size="sm"` (`min-h-[38px]` -> `min-h-[44px]`), `DropdownMenu` menu items (`min-h-[40px]` -> `min-h-[44px]`), `Toast` dismiss button (`32x32` -> `44x44`), `AppShell` workspace selector & sidebar collapse button (`40px` -> `44px`), `ArtworkPanel` download action (`38px` -> `44px`), and `PalettePanel` selects & colour-count preset chips (`28px/36px/38px/40px` -> `min-h-[44px]`).
3. **Interactive Canvas Screen-Reader & Keyboard Accessibility (`features/projects/plate-editor-workspace.tsx`):**
   - Added `min-w-0` across all three responsive workspace grid columns (`Desktop`, `Tablet`, `Mobile` stacking) to prevent wide badges or canvases from causing horizontal overflow.
   - Added `tabIndex={0}`, `aria-describedby` screen-reader dimension/zoom/plate/keyboard instructions, and `Arrow` key panning on the viewport region; marked the pointer-only optimistic `<canvas>` overlay `aria-hidden="true"`.
4. **Contrast & Visual Tokens Verified (`app/globals.css`):**
   - High-contrast neutral palette (`#0f172a` ink, `#334155` secondary, `#475569` muted, `#18366f` accent on `#ffffff`/`#f4f6f9`), `:focus-visible` outline rings, `.ts-table-region` keyboard-scrollable containers, `.ts-colour-swatch` `forced-color-adjust: none`, and `prefers-reduced-motion` support verified in CSS.

---

## 6. Remaining Open / External Risks & Deferred Items

| Item | Severity | Category | Status & Workaround |
|---|---|---|---|
| **Customer Artwork Fixtures & Accuracy Validation (`TS-002`, `TS-103`, `OQ-PROD-14`)** | **High** | External Input Needed | Synthetic multi-colour validation & 10-class regression suites pass; 5–10 real customer artworks + manually approved reference plates under NDA have not yet been supplied. |
| **First Export Contract / TIFF Parameters (`CONF-05`, `OQ-PROD-04..06`, `OQ-SEC-02`)** | **Medium** | External Spec Needed | `ENABLE_TIFF_EXPORT=false` and `PREFLIGHT_TARGET_DPI=None` remain intentionally gated until TIFF compression/bit-depth/polarity/target-DPI contracts are confirmed. `zip_bundle`, `png_plates`, `composite_preview`, `json_manifest`, `csv_manifest` are verified active. |
| **Live Browser E2E Suite (`Playwright`, `TS-104`)** | **Medium** | Verification Tooling | `apps/web/package.json` uses Vitest + jsdom (`49` tests passing) and `next build` (`14/14` routes). Playwright is not installed, so real Chromium layout/bounding-box/contrast inspection was not executed in a live browser binary in this phase. |
| **Staging Infrastructure & Worker Broker (`OQ-TECH-04`, `OQ-SEC-01/03..06`)** | **Medium** | Operational Gate | Background jobs currently dispatch via FastAPI `BackgroundTasks` (protected by `stale_task_timeout_seconds=1800`). Moving to Redis + Dramatiq/Celery, verifying Supabase Storage bucket SSE/RLS in staging, and executing DB/storage restore drills remain required before customer pilot traffic. |
| **R1 vs R2 Workflow Toggle Sign-Off (`CONF-03`, `CONF-04`)** | **Low** | Product Confirmation | Role-gated member/audit admin & revision restore paths pass security tests; confirm R1 vs R2 visibility rules at pilot kickoff. |
| **Minor Unmodified Formatting/Comment Hygiene** | **Low** | Code Hygiene | `npm run format:check` flags Prettier spacing on 9 earlier unmodified `.tsx` files; `engines/separation/editor.py` has 2 untouched >100-char docstring/message lines (`E501`); `apps/api/tests/test_errors_and_logging.py` import grouping flags when `ruff` runs from workspace root rather than `apps/api`. Zero runtime impact. |
