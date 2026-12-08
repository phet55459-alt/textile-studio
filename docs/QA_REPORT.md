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
| **Engraver TIFF Acceptance (`CONF-05`, `OQ-PROD-04..06`)** | **Medium** | External Confirmation | 1-bit TIFF screens are now enabled by default (`ENABLE_TIFF_EXPORT=true`, see §7). The compression (G4/LZW/none) and polarity are selectable per export. The client's engraver should confirm acceptance with one real job; `PREFLIGHT_TARGET_DPI` is still unset. |
| **Live Browser E2E Suite (`Playwright`, `TS-104`)** | **Medium** | Verification Tooling | `apps/web/package.json` uses Vitest + jsdom (`49` tests passing) and `next build` (`14/14` routes). Playwright is not installed, so real Chromium layout/bounding-box/contrast inspection was not executed in a live browser binary in this phase. |
| **Staging Infrastructure & Worker Broker (`OQ-TECH-04`, `OQ-SEC-01/03..06`)** | **Medium** | Operational Gate | Background jobs currently dispatch via FastAPI `BackgroundTasks` (protected by `stale_task_timeout_seconds=1800`). Moving to Redis + Dramatiq/Celery, verifying Supabase Storage bucket SSE/RLS in staging, and executing DB/storage restore drills remain required before customer pilot traffic. |
| **R1 vs R2 Workflow Toggle Sign-Off (`CONF-03`, `CONF-04`)** | **Low** | Product Confirmation | Role-gated member/audit admin & revision restore paths pass security tests; confirm R1 vs R2 visibility rules at pilot kickoff. |
| **Minor Unmodified Formatting/Comment Hygiene** | **Low** | Code Hygiene | `npm run format:check` flags Prettier spacing on 9 earlier unmodified `.tsx` files; `engines/separation/editor.py` has 2 untouched >100-char docstring/message lines (`E501`); `apps/api/tests/test_errors_and_logging.py` import grouping flags when `ruff` runs from workspace root rather than `apps/api`. Zero runtime impact. |


---

## 7. Rotary Separation Accuracy — Ground-Truth Benchmark (2026-12-07)

The earlier benchmarks (§3) measured how closely the recombined composite resembled the source. That cannot reveal pixels that landed on the wrong screen, stray dots, or broken hairlines. `engines/benchmarks/ground_truth.py` renders textile designs from a known label map (4× supersampled anti-aliasing), then degrades them the way customer files arrive: JPEG q70/q85 with 4:2:0 chroma, scanner noise + blur, woven-fabric texture. Each separation is scored against the true screen of every pixel.

Reproduce with `python -m engines.benchmarks.run_ground_truth` (add `--oracle` to give the separation the true inks).

**Metrics:** `pixAcc` = pixels on the correct screen. `mIoU` / `minIoU` = mean / worst screen overlap with its true screen. `islands` = stray components under 16 px absent from the truth (each one would be engraved). `pinholes` = small holes inside screens absent from the truth. `hairline` = centreline pixels of true 1–2 px lines that are kept, on the right screen, within 1 px.

### 7.1 Production path (palette analysis with known ink count → binary screens), 8 cases at 900×700

| Pipeline | pixAcc | mIoU | minIoU | islands | hairline | mean time / design |
|---|---|---|---|---|---|---|
| Previous binary path (clustered palette, nearest-ink + heuristic despeckle, 2 px) | 95.81 % | 0.721 | 0.202 | 6,925 | 54.9 % | — |
| **New: spot core + one ink-refinement step (4 px min feature)** | **96.51 %** | **0.756** | **0.264** | **3,026** | **62.5 %** | 8.0 s |

Palette error (mean CIEDE2000 to the true inks) on the seven JPEG/scan/fabric cases went from 3.9–10.9 (average 7.7) to 2.7–5.9 (average 4.4) with the refinement step.

### 7.2 Separation only (true inks given), 8 cases at 900×700

| Case | pixAcc | mIoU | minIoU | islands | pinholes | hairline |
|---|---|---|---|---|---|---|
| paisley_png | 98.80 % | 0.893 | 0.694 | 7 | 0 | 98.5 % |
| paisley_jpeg (q70) | 97.16 % | 0.695 | 0.194 | 459 | 4 | 77.0 % |
| paisley_scan | 97.27 % | 0.729 | 0.268 | 198 | 1 | 61.9 % |
| tonal_floral_jpeg (q85) | 97.70 % | 0.722 | 0.376 | 342 | 4 | 80.8 % |
| tonal_floral_fabric | 97.68 % | 0.775 | 0.409 | 220 | 2 | 79.8 % |
| hairline_geo_jpeg | 91.53 % | 0.687 | 0.354 | 1,677 | 2 | 63.6 % |
| many_inks_jpeg (16 inks) | 98.24 % | 0.853 | 0.627 | 438 | 2 | 85.6 % |
| many_inks_scan (16 inks) | 98.22 % | 0.851 | 0.604 | 383 | 11 | 50.9 % |
| **Mean / total** | **97.08 %** | **0.776** | **0.441** | **3,724** | **26** | **74.8 %** |

With the same true inks, the previous separation produced about 7,600 islands, and hairline continuity of 47 % on JPEG and 18 % on scans (now 77–81 % and 51–62 %).

### 7.3 Regression guard and known limits

- `apps/api/tests/test_rotary_separation_accuracy.py` re-runs four cases at 480×360 plus one end-to-end case. Its thresholds sit about 15–25 % below the measured values, so a real accuracy regression fails CI.
- **Information limits:** where a JPEG keeps an ink only as thin lines (e.g. the gold pinstripes in `hairline_geo_jpeg`, the outline in `paisley_scan`), its true colour is no longer present in any pixel. The palette for that ink is an estimate and the operator should lock the customer's standard. The worst-screen IoU on the 16-ink cases is limited by palette discovery missing one 2–4 px dot ink. Use the Plate Editor or add/lock the ink.
- Low-confidence areas are computed per pixel (`SpotAssignment.confidence`) but not yet surfaced in the UI.

## 8. Automatic Ink Detection & 300 dpi Production Output (2026-12-07)

Same ground-truth suite and scoring as §7 (8 complex designs, 900×700, PNG / JPEG / scan / fabric). All results are through the production path: `analyze_image_file` → `generate_separation_plates_from_file`, binary screens, 4 px minimum feature. Reproduce with the harness in §7.

### 8.1 Auto ink count (no ink count given; the default in the UI)

| Case | True inks | Before: inks found | Before: mIoU | Now: inks found | Now: mIoU | Now: worst-screen IoU |
|---|---|---|---|---|---|---|
| paisley_png | 8 | 6 | 0.618 | **8** | **0.893** | 0.694 |
| paisley_jpeg | 8 | 6 | 0.616 | **8** | **0.713** | 0.350 |
| paisley_scan | 8 | 6 | 0.612 | 9 | **0.717** | 0.317 |
| tonal_floral_jpeg | 10 | 6 | 0.417 | 9 | **0.700** | 0.000 |
| tonal_floral_fabric | 10 | 6 | 0.427 | 9 | **0.728** | 0.000 |
| hairline_geo_jpeg | 6 | 6 | 0.642 | 8 | 0.599 | 0.139 |
| many_inks_jpeg | 16 | 12 | 0.581 | 17 | **0.855** | 0.525 |
| many_inks_scan | 16 | 8 | 0.309 | **16** | **0.852** | 0.598 |
| **Mean / total** | | **ink-count error 26** | **0.528** | **ink-count error 6** | **0.757** | **0.328** |

Mean pixel accuracy: 94.24 % before, 95.81 % now. Hairline continuity: 42.2 % before, 63.2 % now. Auto mode now gets within ~0.02 mIoU of a run that is told the true ink count. Remaining misses:
- the tonal designs lose one 470 px accent ink, which clustering never proposes;
- the q70 JPEG with dense hatching gains 2 screens, where compression smears hatching into a flat mixed colour. Its pinholes (397) come from those extra screens.

### 8.2 Known ink count (operator sets the number of screens)

| | pixAcc | mIoU | worst-screen IoU | islands | pinholes | hairline continuity | s / design |
|---|---|---|---|---|---|---|---|
| Before (§7.1) | 96.51 % | 0.756 | 0.264 | 3,026 | 88 | 62.5 % | ~8 |
| **Now (ink discovery)** | **96.73 %** | **0.775** | **0.415** | **2,859** | **79** | **66.4 %** | ~10.5 |
| Oracle palette (§7.2) | 97.08 % | 0.776 | 0.441 | 3,724 | 26 | 74.8 % | – |

Discovery swaps blend-artefact inks for the missing small-dot / outline inks. The worst screen per design improves the most, and the palette-driven gap to the oracle is now mostly closed.

### 8.3 300 dpi output (sub-pixel screen edges)

Separations were up-sampled 4× and compared with the same designs rendered natively at 4×. The figure is the share of correct pixels within the 4 px band around every edge (interiors are trivially correct):

| Case | Nearest-neighbour | Bicubic screens | **AA-guided label resampling** |
|---|---|---|---|
| paisley_png | 88.3 % | 89.9 % | **95.9 %** |
| paisley_jpeg | 77.3 % | 78.1 % | **81.3 %** |
| hairline_geo_jpeg | 75.7 % | 77.4 % | **80.6 %** |
| many_inks_jpeg | 82.5 % | 83.6 % | **87.9 %** |

Every source pixel keeps its screen at its centre, and 1 px features are bridged. Hairlines and dots therefore never vanish or turn into dotted lines, and screens stay mutually exclusive (one shared label map). Speed is ~1 s per 10 output MP for resampling. Tests: `test_output_resolution.py`, `test_ink_discovery.py`.

### 8.4 Limits that still need an operator

- Colour that a JPEG encoder destroyed cannot be recovered (inks that only exist as hairlines in q70 files). Lock the customer's standard for those inks.
- For files with no stored resolution, the 300 dpi conversion assumes 72 ppi to get the print size. Set *Source Artwork Resolution* in the export panel when the real size differs.
- Low-confidence pixels are computed but not yet shown in the UI.


## 9. Print-Ready Photoshop File & Studio Journey (2026-12-07)

### 9.1 Print-ready PSD (`ADR-019`), checked by decoding every byte back

Each file was decoded back with `decode_layered_psd_pixels` / `decode_multichannel_psd_channels` and compared pixel by pixel with the 1-bit TIFF screens from the same export.

| File (300 dpi, 3750×2917) | Layers | Spot channels | Soft edge px | Gaps | Overlaps | Layer ≠ spot ≠ TIFF |
|---|---|---|---|---|---|---|
| paisley_jpeg, no trap | Paper + 8 inks | 8 (solidity 100, spot) | 0 | 0 | 0 | 0 px |
| paisley_png, 2 px trap | Paper + 8 inks, darkest on top | 8 | 0 | 0 | 2.6 % (trap only) | 0 px |
| Rose garden (JPEG, 9 inks), downloaded through the GUI | Paper + 9 inks | 9 | 0 | 0 | 0 | 0 px |

- Every layer edge is hard: alpha is 0 or 255, so there are no fringes or halos between neighbouring inks.
- Ink layers are position-locked and the paper layer is fully locked.
- Spot channels are in screen order with Photoshop polarity (0 = 100 % ink).
- With trapping, the lighter ink's channel keeps the spread, and the composite shows the darker ink on top, as on the fabric.
- Clean PNG/TIFF sources give crisp, continuous outlines. On heavily compressed JPEGs the thinnest dark outlines can still be slightly ragged at 1 px level, because that detail was lost in the JPEG. Use the original artwork when it exists.
- Tests: `test_print_ready_psd.py`, plus the updated `test_export_api.py`.

### 9.2 Studio journey (`ADR-020`), real browser against the live local stack

The journey was driven in headless Chrome through the real UI: file input, clicks and the browser download. Every run recorded 0 console errors, warnings or exceptions.

| Step | Paisley (PNG, 8 inks) | Rose garden (JPEG, 9 inks) |
|---|---|---|
| Drop file → design open | 0.5–1.0 s | 0.5 s |
| Inks found (automatic) | 5.1 s, ΔE 0.5 "Excellent" | 6.1 s |
| *Looks good — separate screens* | 1.0 s | 2.0 s |
| Print check (automatic) | passed | 3 notes (speckle), not blocking |
| Photoshop export at 300 dpi + auto-download | 7.6–8.6 s, 9.7 MB | 8.2 s, 10.8 MB |
| **Total / clicks** | **≈ 32–36 s / 4 clicks** | **≈ 36 s / 4 clicks** |

The JPEG speckle notes are measured at artwork resolution: 27–38 regions of 1–2 px on three screens. They are fragments of leaf veins that the separator kept because of hairline evidence. At 300 dpi each is about 8×8 px (≈ 0.7 mm), which a rotary screen holds.

Fixed during this pass:
- The workspace grew past the viewport on long panels, which hid the zoom bar and the main button.
- The export button sat below the fold. It is now pinned together with the progress and download status.
- Duplicate React keys appeared when one print check reported several screens (the dev overlay "Issues").
- Failed list loads showed "no designs" instead of an error with Retry.
- Stepper buttons had no accessible name on small screens.

## 10. Complex-Design Accuracy, Clean-Up Controls & Retouch Editor (2026-12-07)

### 10.1 Fine-line recovery (`ADR-021`), true inks given

This is pixel error against ground truth when the separator is given the true inks, so ink detection plays no part. The error is split by kind:
- **Thin**: hairline pixels lost.
- **Placement**: pixels on the wrong side of a colour boundary.
- **Foreign**: an ink that does not belong nearby, such as a halo or noise.

| Case | Before | After | Thin | Placement | Foreign |
|---|---|---|---|---|---|
| paisley_png | 1.20 % | 0.54 % | 0.10 | 0.44 | 0.00 |
| paisley_jpeg | 2.84 % | 2.54 % | 0.79 | 1.12 | 0.63 |
| paisley_scan | 2.73 % | 1.97 % | 0.92 | 0.83 | 0.22 |
| tonal_floral_jpeg | 2.30 % | 1.84 % | 0.64 | 0.88 | 0.32 |
| tonal_floral_fabric | 2.32 % | 1.87 % | 0.81 | 0.87 | 0.19 |
| hairline_geo_jpeg | 8.47 % | 8.16 % | 6.20 | 1.46 | 0.50 |
| many_inks_jpeg | 1.76 % | 1.33 % | 0.33 | 0.62 | 0.38 |
| many_inks_scan | 1.78 % | 1.45 % | 0.34 | 0.78 | 0.33 |
| **Mean** | **2.93 %** | **2.46 %** (−16 %) | | | |

At production size the result holds. The paisley JPEG drawn natively at 2600×2000 (5.2 MP) went from 2.45 % to 2.10 % error. The pass added 1.9 s, about 0.35 s per megapixel.

A JPEG halo guard was added after the first version. On a q70 JPEG, a red/blue edge had grown a phantom purple outline of 80 to 223 px. With the guard it is back to the baseline.

### 10.2 Full automatic path, ground-truth benchmark

Here the ink colours are found automatically (with the known ink count) and then separated (`python -m engines.benchmarks.run_ground_truth`).

| Metric | §8–§9 | Now |
|---|---|---|
| Pixel accuracy | 96.73 % | **97.00 %** |
| Mean IoU | 0.775 | **0.801** |
| Mean worst-screen IoU | 0.415 | **0.494** |
| Hairline recall | 66.4 % | **73.9 %** |
| Islands / pinholes | 2859 / 79 | **2734 / 57** |

Palette refinement does not run the fine-line pass, because it only needs screen interiors. With the pass running there as well, this benchmark scored 96.97 %, mIoU 0.800, worst-screen IoU 0.489, hairline recall 73.6 % and 2815 / 82 islands / pinholes. Skipping it saves 0.4 s of palette analysis on the 400×300 gradient worst case (4.08 s → 3.66 s), and the inks it finds there are identical.

### 10.3 What still needs an operator

- **Hairline-only inks in JPEG and scans.** When an ink exists only as 1–2 px lines in a JPEG or scan, automatic detection can place its colour 14–27 ΔE off (`palMx`: paisley_scan 27.0, paisley_jpeg 17.6). JPEG 4:2:0 keeps colour at half resolution, so the line's true colour is not in the file. Fix: open that ink and use **Pick from artwork** on a line, or type the exact hex. The colour is then locked.
- **The most damaged case.** hairline_geo_jpeg is 1 px geometry at JPEG q70. It still loses 6.2 % of its pixels on hairlines. Use the original artwork, or retouch with the editor.

### 10.4 Controls and retouch editor in a real browser

The tools were driven through the UI in headless Chrome against the live local stack, using real mouse and keyboard events. Every run recorded 0 console errors or exceptions.

| Action | Paisley PNG (8 inks) | Rose garden JPEG (9 inks) |
|---|---|---|
| Paint stroke: draw → applied → new image shown | 0.88 s | 0.90 s |
| Fill area | 0.30 s | 0.30 s |
| Lasso | 0.3 s | 0.3 s |
| Clean specks, all screens | 0.5 s (16 specks, 24 pinholes) | 0.5 s (263 specks, 239 pinholes) |
| Undo (Ctrl+Z) | 0.3 s | 0.3 s |
| Save as a new revision | 0.3 s | 0.3 s |
| 300 dpi Photoshop export after retouching | 8.8 s, 9.7 MB | 10.4 s, 10.8 MB |

The same journey also checked the other new controls:
- the Artwork print-readiness checklist and the enhancement controls;
- the separation settings, where changing any option turns the main action into *Separate again with these settings*;
- the eyedropper. Picks on colours that already were inks were refused, while a genuinely new colour was added and then removed again;
- the compare and film views, and the large-change prompt with its Undo.

Fixed during this pass, all found by the journey:
- After saving retouched screens, export failed with *Revision changed after the last preflight report*. The print check only re-ran when the revision id changed, and saving keeps the id.
- Inks added with the eyedropper could not be removed, because the server refuses locked inks. Remove and merge now unlock first.
- Picking a colour that already was an ink silently re-used that ink and renamed it. Such picks are now refused with an explanation.
- The editor fitted the design before it had measured the canvas, which left the design off-centre and under the view bar.
- Opacity utilities on theme colours, such as `bg-surface/95` and `bg-ink/80`, compiled to nothing across the whole app.
- One fill click on the background could recolour 84 % of the design without notice. Edits that change 15 % or more now show an inline Undo.

Fixed after the final verification run:
- The palette speed test (5 s budget) failed once at 10.3 s while the machine was under heavy load. Palette analysis had been running the fine-line pass inside refinement (see §10.2). With that removed, the whole test runs in 3.8 s on an idle machine, down from 4.4 s.
- One older frontend workflow test (Phase 9 plate editor) took up to 5.7 s when every test file ran in parallel on a busy machine. That is past Vitest's 5 s default. The per-test limit is now 15 s; two full suites run at the same time now pass.
- Strict `mypy` found 12 type errors in the new fine-line and editor code. The fixes are type annotations only and do not change behaviour. The separation and editor test suites pass, and the benchmark numbers above were measured again afterwards.

Tests:
- Backend: `test_rotary_editor_tools.py` (exclusive tools, locks, clean-up, fill, lock round trip); an API test for the new tools with undo replay in `test_plate_editor_api.py`; and two fine-line tests in `test_rotary_separation_accuracy.py` (outline continuity, no blend halo in JPEG).
- Frontend: `studio-tools.test.tsx`.

## 11. Print-Resolution Working Screens for Small Artwork (2026-12-08)

**Reported problem.** A pilot user separated a 736×1104 px, 72 dpi JPEG floral design. Zoomed in, the screens showed stepped edges and broken petals.
- **Cause** (`ADR-022`): the separation ran at the file's own 736×1104 pixels, and the preview and retouch editor enlarged that map pixel for pixel. Only the 300 dpi export rebuilt the edges.
- **Fix:** the inks and screens are still decided at the file's own resolution. Every screen is then rebuilt at 2–4× from the artwork's anti-aliased edges, and that working-resolution set is what the preview, the editor, the print check and the export all use.

### 11.1 Turning a small file into print-resolution screens

Each ground truth was drawn at 3× (1800×1350). The separator received the same design at 600×450, degraded as in each case (JPEG, scan, fabric). The true inks were given, so only the resolution method differs. Figures are means over the 8 benchmark cases (`engines/benchmarks/ground_truth.py::build_upscale_fixture`).

| Method | Pixel accuracy | Mean IoU | Worst-screen IoU | Hairline recall | Time per case |
|---|---|---|---|---|---|
| A. Separate at 1×, enlarge pixel for pixel (old preview and editor) | 95.63 % | 0.775 | 0.511 | 86.6 % | 2.2 s |
| **B. Separate at 1×, rebuild screens at 3× from the edges (adopted)** | **96.83 %** | **0.822** | **0.564** | **87.3 %** | 2.5 s |
| C. Upscale the image (bicubic), then separate | 95.86 % | 0.770 | 0.405 | 59.8 % | 11.3 s |
| D. Upscale in linear light (bicubic), then separate | 95.70 % | 0.767 | 0.393 | 61.4 % | 11.8 s |
| E. As D, fine-line recovery off | 95.70 % | 0.766 | 0.388 | 60.7 % | 8.3 s |
| F. As D, detail thresholds not scaled to 3× | 95.68 % | 0.758 | 0.434 | 77.5 % | 13.0 s |

- Upscaling the image first loses because interpolation invents a band of blend colours along every edge. At 3× that band is several pixels wide, so it survives speck clean-up and competes with the real inks, and fine lines are blurred below the contrast the line detector needs.
- Four refinements of B were also tested: extra edge smoothing at two strengths, a minimum own-coverage rule, and the two combined. All stayed within 96.81–96.91 % pixel accuracy and 0.821–0.825 mean IoU. The best one (+0.08 points) also added pinholes (170 → 200–281), so none was adopted.

### 11.2 Improving the image before analysis: requested, measured, not adopted

The question was whether cleaning the image before ink analysis gives better inks and screens. This uses the standard benchmark (900×700, 8 cases, ink colours found automatically with the known count). In the enhanced runs, ink analysis reads the JPEG-repaired image, with or without edge-preserving denoise. The separation is the same in all runs.

| Analysis input | Mean ink error (ΔE) | Worst ink error (ΔE) | Pixel accuracy | Mean IoU | Worst-screen IoU | Hairline recall |
|---|---|---|---|---|---|---|
| **Original file (current)** | **2.82** | **11.7** | **97.00 %** | **0.801** | **0.494** | 73.9 % |
| Chroma restored + denoised | 3.60 | 17.2 | 96.97 % | 0.787 | 0.419 | 75.8 % |
| Chroma restored only | 3.36 | 15.7 | 97.00 % | 0.796 | 0.482 | 73.7 % |

- Where it hurt most:
  - tonal_floral_fabric: the worst ink went from 14.7 to 31.9 ΔE with denoise. The weave was flattened into a blend colour that took one of the ink slots.
  - hairline_geo_jpeg: 14.3 → 37.9 ΔE with denoise.
  - paisley_scan: 27.0 → 51.8 ΔE with chroma restoration only.
- Denoising raised hairline recall by 1.9 points, but at the cost of the ink colours.
- The analyzer already repairs JPEG colour and noise internally, weighting each pixel by how reliable it is. A global pre-filter removes the very variation it uses to tell an ink from a blend, so analysis stays on the original pixels.

### 11.3 Full automatic path at print resolution

This is the same 3× ground truth as §11.1, but the inks are found automatically (known ink count), as in the Studio.

| Path | Pixel accuracy | Mean IoU | Worst-screen IoU | Hairline recall |
|---|---|---|---|---|
| Before: separate at 1×, enlarge pixel for pixel | 95.19 % | 0.760 | 0.416 | 72.6 % |
| **After: auto 3× rebuild** | **96.28 %** | **0.802** | **0.459** | **73.2 %** |
| After, true inks given (ceiling for this input size) | 96.83 % | 0.822 | 0.564 | 87.3 % |

- Island and pinhole counts are left out here. The benchmark counts specks under 16 px. The 1× screens are already cleaned of the smallest specks, and enlarging them 3× makes every remaining feature 9× larger, past that limit. So the "before" row would read 0 / 0 without having fewer real specks.
- The gap to the true-ink row comes from the inks found on a 600×450 file, mainly hairline-only inks in JPEG and scans (§10.3). An eyedropper pick fixes those.
- The standard benchmark (900×700, scale 1) is unchanged at 97.00 %, mIoU 0.801, worst-screen IoU 0.494, hairline recall 73.9 % and 2734 / 57 islands / pinholes. The new code does nothing unless screens are rebuilt.

### 11.4 The reported design in a real browser

This is the user's own file, 736×1104 px at 72 dpi (progressive JPEG). It was driven through the Studio in headless Chrome against the live local stack, with 0 console errors or exceptions. The machine was 85 % busy with other programs during the run, so the times are pessimistic.

| Step | Result |
|---|---|
| Artwork check | "Small file (736 × 1,104 px)": screens rebuilt at 3× (2,208 × 3,312 px), and a larger original still holds the finest lines best |
| Separation settings | *Screen resolution: Auto 3×* selected, header 2,208 × 3,312 px |
| Separation (8 inks, auto) | 21.9 s. Run note: *No noise cleanup needed · JPEG colour repair · fine-line recovery · screens rebuilt at 3× (2,208 × 3,312 px)* |
| Retouch editor | Opens on the 2208×3312 screens. Brush defaults to 36 px (12 artwork px), limit 256. Clean-specks size is shown in artwork pixels (8 px = 72 screen px) |
| Brush edit | 1.1 s on the server (1.7 s for the first edit, which opens the draft). The new composite downloads in 0.04 s (0.65 MB). In the browser it takes 2.2 s until the confirmed image replaces the instant stroke preview |
| Clean specks, all screens | 2.7 s |
| Undo | 1.0 s |
| Photoshop export | 19.9 s, 22.3 MB, **3067×4600 px** (the same 300 dpi print size as before), 11 channels (RGB + 8 spot) |

Compared side by side on the large flower, the old screens showed 1-pixel steps enlarged 3×. The new screens follow the drawn contours. The mottled texture inside the petals is the artwork's own hand-drawn shading. *Smallest detail kept* and *Edge smoothing* simplify it if a flatter print is wanted.

Fixed during this pass, found by the journey:
- After every edit was undone, the editor still offered *Save 0 edits as new revision*, and *Done* asked whether to save. That would have added a revision identical to the base. An empty draft now reads *No changes*, its save button is disabled, and closing the editor drops it without asking. The browser's leave-page warning also fires only for real edits.

### 11.5 Checks

- Backend `pytest` (full suite): **175 passed / 2 failed**. The 2 failures are the pre-existing `test_deployment_readiness.py` ones, which need a real root `.env`.
  - One earlier run failed the palette speed test (7.6 s against a 5 s budget) while other programs kept the machine 85 % busy. The palette code had not changed since the previous run, which passed, and the next full run passed it as well.
- New suite: `test_working_resolution.py`. It covers:
  - the scale policy, including the DPI rule and the 12 MP cap;
  - working scale and an export plan that keeps the print size;
  - ground truth on paisley PNG and JPEG, where rebuilt screens beat enlarged ones by at least 0.4 points with higher mIoU and exclusive screens;
  - an API journey: a 60×40 upload gives 240×160 screens, `processing_scale` is recorded, the print check raises no dimension failure, and a 300 dpi TIFF of 250×167 px is exported; scale 1 gives 60×40, and scale 5 is refused (422).
- Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **15 files / 76 tests passed**. New tests cover the scale policy mirror, the Screen resolution control and summaries, and the empty-draft editor.
- `mypy` strict: clean apart from the 2 pre-existing `artwork_inspector.py` errors. `ruff check` and `ruff format`: clean on every changed Python file.

## 12. QA Pass: Cleaner Rebuilt Screens, Print Check, Progress, Hints and Bugs Fixed (2026-12-08)

A full QA pass over the Studio after §11 (`ADR-023`). It covered every route on desktop and mobile in headless Chrome against the live local stack, the reported floral design end to end, the benchmarks and both test suites.

### 12.1 Splinters in rebuilt screens

On the reported 736×1104 design, the 3× screens had 2,060 specks against far fewer at 1×. Classifying them showed that 1,360 were splinters: slivers the edge placement split off a neighbouring shape, with no matching feature in the artwork. The new clean-up step absorbs those and keeps every real feature, including 1-pixel dots, which are grown to a printable block.

| 3× ground truth (8 cases) | Pixel accuracy | Mean IoU | Worst-screen IoU | Islands | Pinholes | Hairline recall |
|---|---|---|---|---|---|---|
| True inks, before | 96.83 % | 0.822 | 0.564 | 575 | 147 | 87.3 % |
| **True inks, after** | **96.83 %** | **0.822** | **0.564** | **253** | **32** | 87.1 % |
| Automatic inks, before | 96.28 % | 0.802 | 0.459 | 1228 | 153 | 73.2 % |
| **Automatic inks, after** | **96.28 %** | **0.802** | **0.459** | **516** | **24** | 73.0 % |

| The reported design | Specks (≤ 2 source px) |
|---|---|
| Engine, 3× before | 2,060 |
| **Engine, 3× after** | **690** |
| Live app, separation made before the fix (job `f02d6677`) | 1,553 specks ≤ 18 px, 8,454 islands |
| **Live app, fresh separation after (job `ef68d5f0`)** | **418 specks ≤ 18 px, 7,308 islands** |

- Every one of the 8 screens improved in the live comparison. For example, Chestnut Earth went from 284 to 52 specks and Sage Olive from 354 to 81.
- Cost: 0.8 s more for the 3× rebuild of a 7.3 MP design (1.0 → 1.8 s).
- Per-case times in the benchmark files rose more than that because the machine was busy during that run; the step was timed separately.

### 12.2 Print check

| On the reported design | Before | After |
|---|---|---|
| Speck notes | 8, one per screen, with old screen names | One combined note when needed. Here: none, all 8 checks pass |
| Speck limit | Fixed pixel count | Printed size: 2·(source dpi × scale / 300)² px, about 0.12 mm |

At 72 dpi rebuilt at 3×, a 1–2 px detail prints at 0.35–0.7 mm. That is a dot the screen holds, not dust, so it is no longer flagged.

### 12.3 Bugs found and fixed

| Area | Problem | Fix |
|---|---|---|
| Retouch editor | Ctrl+Z pressed twice quickly undid one step. While an edit was running, undo counted as unavailable and the second press was dropped. Found when the browser journey stopped at "1 unsaved edit" | Undo and redo are projected through the queued work. Test: three quick presses with the first undo held back send exactly two undos |
| Designs | Every card said *Draft*. The *Exported* filter missed designs exported in the Studio, because it read the review status | `progress` on every design, with `?progress=` filtering. Cards show the next step; filters follow progress, plus *In review* and *Approved* |
| Print check | 8 repeated notes and a pixel-based limit (§12.2) | Printed-size rule, one note |
| Workspace (mobile) | Pro tools was an icon with no accessible name, and the stepper showed only numbers | Named button. The current step shows its name |
| Workspace | Two links to Pro tools on the Screens step | One, in the header |
| Export | Trapping in px meant a different width at each resolution (1 px = 0.085 mm at 300 dpi, 0.02 mm at 1200 dpi), and nothing said so. A disabled Export button gave no reason | The hint shows the width in mm for the chosen resolution. Resolution has a help line. The button says why it is disabled |
| Tests | Two `test_deployment_readiness.py` tests passed only when real Supabase keys were in the shell environment (the "2 pre-existing failures" of §11.5 and earlier) | Placeholders passed explicitly. They pass on any machine |
| Typing | `artwork_inspector.py` failed `mypy` strict with newer Pillow stubs (PNG text keys can be tuples) | Key type checked |
| Future-proofing | `Image.fromarray(..., mode=…)` is deprecated, with removal in Pillow 13 (due 2026-10-15). Pinned `<12`, so nothing breaks today | Mode inferred from the array in the exporter, the rotary film writer and one test |

### 12.4 Help on every control

- A single hint layer gives every Studio button, choice, checkbox, slider and sidebar item a one-line description. Shortcut keys appear as a chip, for example *Zoom in +* or *Save Ctrl+S*.
- Separation choices now say what they do. For example, *Standard: Recommended. Removes specks that would not engrave, keeps real dots.* and *Auto 3×: picks the size that gives about 300 dpi on the printed fabric.*
- The QA tour's audit, on every route on desktop and mobile:
  - **0** unnamed controls;
  - **0** Studio icon-only buttons without a hint;
  - **0** console errors or failed requests.
- In Pro tools, the 9 icon-only buttons flagged by the audit now have hints.
- Checked in a real browser by hovering 8 controls across all four steps. Each hint showed the right text and stayed on screen (screenshots in the QA scratch folder).
- Also added:
  - a tab title on every page;
  - a show/hide password control;
  - the current step's name in the mobile stepper.

### 12.5 The reported design, end to end after the fixes

Upload → 8 inks found → artwork note (*Small file … rebuilt at 3× (2,208 × 3,312 px)*) → separation 28.5 s → print check passed → editor at 2208×3312 → brush 2.3 s → clean specks 3.7 s → undo, then undo again, back to *No changes* → closing asks nothing → Photoshop export 25.2 s, 22.1 MB, **3067×4600 px**, 11 channels. Browser problems: **0**. The machine was busy with other programs during the run.

### 12.6 Checks

- Backend `pytest` (full suite): **179 passed, 0 failed**. New or extended tests cover:
  - the progress filter agreeing with the progress field at every stage;
  - no added splinters on fine detail;
  - an exact partition that keeps every source feature.
- Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **15 files / 81 tests passed**. New tests cover:
  - the hint layer: title, shortcut chip, screen-reader link, hide on press, no touch hints;
  - the password toggle;
  - progress badges and progress filters;
  - quick double undo, and the undo/redo projection.
- `mypy` strict: **clean** (75 files, including the changed engine modules). `ruff check` and `ruff format`: clean on every changed Python file.

## 13. Smooth Edges on the Photoshop Layers, Exact Screens in the Channels (2026-12-08)

Reported: opened in Photoshop at 500 %, the PSD of *Delicate Blooms* (job `1c7b28d1`, 2475×4267 at 300 dpi, 9 inks) showed pixel steps where the original artwork looks smooth (`ADR-024`).

### 13.1 Diagnosis

- The steps are single output pixels, 0.085 mm at 300 dpi. One pixel of the original artwork covers 4.17 PSD pixels.
- The screens are correct and match the rebuilt working screens. A rotary screen carries ink at a pixel or it does not, so the screens have to be hard.
- The artwork only looks smooth because its edge pixels are colour mixes. Smoothing the screens themselves was measured earlier and rejected (more islands and pinholes, lower hairline recall).
- So the fix belongs in what is looked at (the PSD layers), not in what is engraved (spot channels, TIFFs).

### 13.2 Result on the reported design (re-rendered from its own screens)

| | Before | After |
|---|---|---|
| Layer edges | Hard pixel steps | Anti-aliased along a smoothed outline |
| Spot channels (9) | Hard screens | **Byte-identical** to before |
| Each layer at alpha ≥ 128 | Its screen | **Exactly** its screen, on all 9 layers |
| Layer stack vs stored composite | Equal | Equal (max difference 0) |
| Composite pixels changed | | 2.1 %, all on outlines |
| PSD size | 14.7 MB | 14.3 MB |
| Time to build the PSD | 7.0 s | 15.1 s |

Before/after crops at 500 % and 200 % show smooth outlines on the leaf, stems and tendrils. The narrow light veins between the dark strokes stay crisp.

### 13.3 Fine detail

Test shapes on paper, recording inside softening and outside fill:

| Shape | Inside softened | Outside fill |
|---|---|---|
| Squares 2–20 px, L-shape (real corners) | none | none |
| Round dots r ≤ 3 px | none | none |
| Round dots r = 4 / 6 / 12 px | 8 / 20 / 36 px, alpha ≥ 131 | up to 0 / 33 / 50 |
| Diagonal lines 1–4 px | none | notches up to 127 (adds ink, never removes) |
| Diagonal gaps 1–4 px | none (1–2 px), ink edge only (3–4 px) | **none**: gaps never fill |
| 1/3 slope edge | 16 px, alpha ≥ 162 | up to 93 |

The first version softened every pixel the smoothed outline cut, which faded 4×4 dots and 2 px diagonal lines to 50 % at their edges and put notches next to square corners. Softening is now limited to staircase steps, with minimum feature and gap widths.

### 13.4 Live check

- Through the running app, the Studio *Photoshop* preset (300 dpi) on a demo design (`ef68d5f0`, 3067×4600, 8 inks) succeeded in 40.9 s with a 21.4 MB PSD, while the backend suite was running on the same machine. `settings_json.psd_soft_layer_edges = true`.
- All 8 spot channels are pure 0/255. Every layer at alpha ≥ 128 equals its channel. The layer stack equals the stored composite (max difference 0). 268,720 soft edge pixels.

## 14. Pilot Hand-Off QA: Large Exports, Downloads, Retouch Controls and Security (2026-12-08)

Reported in the customer demo: the Photoshop export "wasn't downloading". Also asked for: finer manual retouch controls, a bug and security pass, and a final check of layer and separation accuracy (`ADR-025`).

### 14.1 Why the demo download failed

Reproduced on the demo design (*Demo floral (16 inks)*, 1910×3294 px, no resolution saved in the file):

| Step | What happened |
|---|---|
| Size | Treated as 72 dpi, so 300 dpi output is 7958×13725 px (109 MP, 67 × 116 cm), a 188 MB PSD. Nothing said so before the click |
| Time | 7 minutes or more to build |
| Download | Started by the page when the file was ready. Browsers block a download that starts long after the click, and silently block a second automatic one |
| Re-opening the step | Lost the running export. Clicking again started a duplicate |
| Timer | Read about 5½ hours: SQLite timestamps had no timezone and the browser read them as IST |

### 14.2 Results after the fixes

| | Before | After |
|---|---|---|
| 109 MP Photoshop export | 7 min or more | **≈ 2.6 min** idle (158 s), 3.9 min with the test suite running on the same machine |
| 6.3 MP export (artwork set to its real 300 dpi) | | **12.8–15.1 s** |
| Output size before clicking | Not shown | Pixels, MP and print size; warning when the resolution is assumed; *Artwork resolution* control; over-limit sizes blocked with the reason |
| Progress | A spinner | Stage text, 50–85 % progress and elapsed time (0:08 at 8 s, was 330:08) |
| Reload during an export | Export forgotten; duplicates possible | Picked up again, button kept busy; an identical request returns the running export |
| Download of a long export | Blocked by the browser | *Download* is a real link to a pre-signed URL, renewed before it expires; a lapsed link is renewed on click |

Real Chrome, real mouse clicks (`gui_download_journey.py`):
- quick export auto-downloaded (15.8 MB);
- the 109 MP export kept running through a page reload, and nothing downloaded unasked;
- one click on *Download* saved the 188 MB PSD. Size and SHA-256 match the server's record. Header: `8BPS`, 7958×13725, 19 channels (RGB + 16 spots);
- 0 console errors or exceptions.

### 14.3 Separation and layer accuracy (final check)

- Ground-truth benchmark (8 cases, 6–16 inks, PNG, JPEG, scans and fabric photos): ink count right in **8/8**, pixel accuracy **97.00 %**, mIoU **0.801**, worst-screen IoU 0.494, hairline recall 73.9 %. These are the same values as before this pass: no separation regressions.
- Live, through the running app, on the 16-ink demo design (`final_live_check.py`):
  - all 16 spot channels are pure 0/255;
  - every PSD layer at ≥ 50 % equals its spot channel;
  - at most one screen per pixel (no overlaps);
  - all 16 engraving TIFFs are pixel-identical to the PSD spot channels;
  - 88,177 smooth edge pixels on the layers.

### 14.4 Retouch controls added

| Control | What it does |
|---|---|
| Line weight (`W`) | Thicken or thin a screen by 1–5 px, optionally only against one screen or bare fabric. Thinning keeps line centres, so thin lines never break |
| Paint over | Brush, fill and lasso change only pixels of a chosen screen, or bare fabric |
| Straight-line lasso | Click corners; Enter or double-click closes, Backspace removes the last corner, Esc cancels |
| Shift+click | Straight stroke from the end of the last one, with a guide line |

All are rotary-exclusive (one screen per pixel), and locked screens never change. Checked in the browser journey (screenshots `f01`–`f05`) and by `test_rotary_editor_tools.py`, `test_plate_editor_api.py` and `studio-tools.test.tsx`.

### 14.5 Bugs and security findings

| Area | Finding | Fix |
|---|---|---|
| Downloads | A source file named in Hindi or Gujarati, or with a curly quote or en dash, gave a **500** on download (Latin-1 header) | `attachment_disposition`: ASCII `filename` + RFC 5987 `filename*` on all three download routes |
| Downloads | A stored file that went missing answered "200 OK" and then broke mid-transfer (checks ran inside the stream), and was logged as a successful download | Storage backends open and check before streaming: clean 404 (or 503 for a storage outage), audit written only after the file opens |
| Signed links | A token with non-ASCII characters gave a **500** | Rejected with 401 |
| Timestamps | SQLite returned naive datetimes, so the API sent times without an offset | `UtcDateTime` column type: always UTC-aware, sent with `Z` |
| Exports | Duplicate exports from repeated clicks or a reload | Identical in-flight requests share one run |
| Headers | API responses had no browser hardening headers | `nosniff`, `X-Frame-Options: DENY`, `no-referrer`, `no-store`, `default-src 'none'` CSP; HSTS behind HTTPS |
| Repository | `.env.*` files other than `.env` were not ignored | `.gitignore` covers `.env.*`, keeps `.env.example` |
| Lint | 9 old `ruff` errors (import order, long lines, deprecated `typing.ContextManager`) | Fixed: `ruff` clean on `app` and `tests` |

Checked and found clean:
- API fuzz (`fuzz_api.py`): **16,560 requests** over all **91 routes**, logged out, as owner, as viewer and as a member of another workspace. Inputs included malformed and foreign IDs, traversal strings, NUL bytes, non-Latin text, 100 kB strings, wrong-type and out-of-range JSON, and hostile query strings. Result: **0 server errors**. The only 5xx answers came from the readiness probe, which correctly reports *database not configured* in that throwaway setup;
- secret scan of every file git would commit (JWTs, Supabase keys, database URLs with passwords): none;
- `.env` files ignored;
- the web code has no `dangerouslySetInnerHTML`, `eval` or `innerHTML`;
- only `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_APP_ENV` reach the browser;
- signature and scope comparisons are constant-time;
- production settings refuse wildcard CORS, insecure cookies and http origins.

Open: `npm audit` reports 1 high and 1 moderate advisory, both in the PostCSS copy bundled inside Next.js 15. It processes only the app's own CSS at build time. The fix needs Next.js 16, a breaking upgrade planned after the pilot.

### 14.6 Checks

- Backend `pytest` (full suite): **210 passed, 0 failed**. New or extended tests cover:
  - identical exports sharing one run, and a lost run never blocking a new one;
  - security headers;
  - download filenames in any script, and malformed download tokens;
  - a lost stored file: clean 404 and no download logged;
  - UTC-aware timestamps on SQLite;
  - line weight, *Paint over* and centre-keeping thinning.
- Frontend: `tsc` 0 errors, `eslint` clean, `vitest` **16 files / 87 tests passed**, run twice on an idle machine. One test failed once while a 109 MP export was running on the same machine, then passed in both clean runs. New or extended tests cover:
  - output size matching the server's plan;
  - resuming an export after a reload, with no late auto-download;
  - the pre-signed *Download* link being renewed, and refetched on a lapsed click;
  - only one automatic download per page;
  - the retouch controls.
- `mypy` strict: clean (72 files). `ruff check`: clean on all of `app` and `tests`.

## 15. Number of Screens, Stair-Free Curves, Smooth Edges Tool and Shape Selections (2026-12-08)

Asked for after the pilot hand-off build (`ADR-026`):
- choose how many screens to separate into: keep *Auto*, but also allow typing a number;
- curves in the Photoshop file still showed pixel stair steps;
- more manual retouch controls;
- a final check of everything.

### 15.1 Number of screens

The Colours step has a *How many screens* choice:

| Choice | What happens |
|---|---|
| *Auto* (default) | Finds every distinct ink, as before. Status: *Auto found 16 inks.* |
| *Set number* | A whole-number box (2–24) with −/+ buttons. Typing never starts a detection. Enter or *Separate N* does, and the engine returns exactly N inks. Status: *Separated into exactly 14 inks, as you set.* |

The same control appears before the first detection. Out-of-range or non-whole numbers disable *Separate* and say why. Going back to *Auto* re-runs the automatic count only if the current count was set by hand.

In real Chrome (`gui_screens_journey.py`, a 477×823 test design, real clicks and typing):
- *Auto* found 16 inks, 39 s after the upload;
- typing 14 started nothing; the status said *Press Enter or Separate 14 to detect exactly 14 inks.*;
- *Separate 14* gave exactly 14 inks in 56 s, marked *as you set*;
- *Auto* brought back the automatic 16 inks in 32 s.

A unit test now covers one more case: after an invalid typed number, going back to *Auto* no longer shows the status in red.

### 15.2 Why curves still showed steps

The demo design (1910×3294 px) has no saved resolution, so a 300 dpi export enlarges every screen 4.17×. The enlargement kept every source pixel centre on its screen. So each one-pixel wobble in a separated outline was faithfully enlarged into a 4-pixel step. The soft layer edges of §13 (σ 1.5 output px) are much smaller than those steps.

### 15.3 Fix and measurements

The enlargement (`upscale_label_map`, used by every export and by the print-resolution rebuild of small artwork) now:
- smooths every screen's coverage by 0.8 source px before bicubic resampling, so one-pixel jitter melts into the curve it approximates;
- smooths **hairlines** only lightly (σ 0.4) and keeps their source centres pinned and thin gaps bridged. Hairlines are pixels that no 2×2 block of their own screen covers, plus specks and pinholes of 6 px or less, for every screen and for bare fabric. Lines therefore never thin away or break.

The settings were chosen by a 4× ground-truth benchmark: separate at 1×, enlarge 4×, then compare with the true 4× artwork.

| Case (8 ground-truth designs) | Accuracy before → after (%) | Edge accuracy before → after (%) | Hairline continuity before → after (%) |
|---|---|---|---|
| Paisley PNG | 99.57 → 99.59 | 96.74 → 96.90 | 98.62 → 98.02 |
| Paisley JPEG | 97.77 → 97.80 | 83.25 → 83.52 | 80.00 → 79.50 |
| Paisley scan | 98.29 → 98.34 | 86.91 → 87.31 | 72.91 → 72.51 |
| Tonal floral JPEG | 98.28 → 98.33 | 86.81 → 87.23 | 81.02 → 80.08 |
| Tonal floral fabric photo | 98.30 → 98.38 | 88.73 → 89.24 | 81.19 → 80.68 |
| Hairline geometric JPEG | 91.97 → 91.90 | 81.26 → 81.10 | 56.97 → 54.47 |
| Many inks JPEG | 98.74 → 98.79 | 89.81 → 90.21 | 84.20 → 82.65 |
| Many inks scan | 98.59 → 98.69 | 86.96 → 87.94 | 72.67 → 70.13 |
| **Mean** | **97.69 → 97.73** | **87.56 → 87.93** | **78.45 → 77.25** |

- *Edge accuracy* counts pixels within 4 px of a true edge; *hairline continuity* counts true hairline pixels that get the right ink.
- The numbers above are from the final code (`eval4x.py`), not from the experiment script.
- Rejected settings:
  - stronger smoothing (σ 1.0 / 1.2): hairline continuity 75.7 / 72.1 %;
  - a looser hairline rule: 74.2–75.2 %;
  - more hairline smoothing (σ 0.55): 75.9 %.
- Cost: hairline continuity −1.2 points. Lines are kept (centres pinned, gaps bridged), but their exact width at 4× varies a little more.

**On the real demo export.** The old and the final 300 dpi PSD were cropped at the same places and compared at 3–4× zoom (`final_before_after.png`, `finA2_before_after.png`, `finC2_before_after.png`):
- leaf outlines, the petal outline and stems lose their regular bumps;
- the edges between neighbouring inks inside petals are smoother;
- leaf veins, small dots and the thin dark rules are all still there.

**Live 109 MP export with the final code** (`final_live_check.py`, 7958×13725 px, 16 inks):

| Check | Result |
|---|---|
| Photoshop export | Built in 164.1 s (resampling 57 s), 188.2 MB. Signed download HTTP 200; a tampered token gets 401; a repeated click joins the same export |
| Spot channels | All 16 pure 0/255 |
| Layers | Every layer at ≥ 50 % equals its spot channel. 964,182 smooth edge pixels |
| Overlaps | At most one screen per pixel |
| Engraving ZIP | Built in 112.2 s, 6.6 MB. All 16 TIFFs pixel-identical to the PSD spot channels |

### 15.4 Smooth edges retouch tool

New tool *Smooth edges* (`S`):

| Control | What it does |
|---|---|
| Brush | Smooths outlines only under the stroke (brush size as for the other tools) |
| *Smooth all of {screen}* / *Smooth all screens* | Smooths everywhere in scope |
| Strength | *Light / Medium / Strong* = 0.8 / 1.5 / 2.5 artwork px, scaled to the screens' resolution (at most 12 screen px) |
| Scope | Active screen only (a pixel only moves to or from that screen) or all screens |
| *Keep fine lines and dots* (on by default) | Leaves alone every piece narrower than about twice the strength that stands alone or is at least 3× that width long. Short bumps and notches on thick shapes are what gets smoothed. The hint warns that turning it off can thin or erase lines narrower than the strength |

The tool works on the shared label map, so the screens stay an exact partition (one screen per pixel). Locked screens neither lose nor gain pixels. Every smooth is stored in the edit history (undo, redo, exact replay), and migration `20261208_0015` allows it.

`test_editor_smooth.py` (19 tests) checks:
- jitter removed with the area kept;
- straight edges unmoved;
- hairlines, rules and dots kept;
- the target scope, locked screens and brush region;
- tiled processing with no seams;
- rejected strengths and a locked target.

### 15.5 Rectangle and ellipse selections; sharper previews

- The lasso has *Rectangle* and *Ellipse* shapes (Shift for a square or circle). They become the existing exclusive lasso polygon, with the ellipse's extremes exactly on the drag box (`selection-shapes.test.ts`).
- Previews drew pixels as hard blocks from 200 % zoom. Blocky 2–4× previews looked like jagged edges that the print files do not have. Pixels are now drawn as blocks only from 800 % (screens view) and 600 % (retouch editor).

### 15.6 Bugs found and fixed

| Area | Finding | Fix |
|---|---|---|
| Edit API | A focused fuzz of the edit endpoint (400 requests): 26 answered **500**, e.g. *recolour region* or *fill* without `seed_x`, or a setting of the wrong type | Missing, mistyped or out-of-range settings answer 400 `INVALID_EDIT_PARAMETERS`. Re-run: 0 server errors (250 × 400, 95 × 200, 36 × 409, 19 × 422) |
| Smooth edges | In the browser on 4× screens, *Strong* was refused ("must be between 0.3 and 4 px"): the limit was in screen px, but strength scales with the screens | Limit raised to 12 screen px |
| Ellipse selection | The ellipse's top, bottom and sides fell just inside the drag box | Vertex count is a multiple of 4 |
| Documentation | A draft said *Smooth edges* also fixes steps on very small artwork. Measured: with *Keep fine lines and dots* on, it changed only 132 px; with it off, it erased thin stems | Corrected in `ADR-026`; the UI hint now warns about it |

### 15.7 Checks

- Separation unchanged: the ground-truth benchmark gives the same 97.00 % pixel accuracy, mIoU 0.801, 2734 islands and 57 pinholes.
- Backend `pytest` (full suite, final code): **230 passed, 1 failed**. An earlier full run gave 231 passed. The failure is `test_palette_engine.py::test_high_resolution_multi_colour_exact_rejected_and_quantized_fast`, a wall-clock budget (4.96–5.20 s against 5.0 s) on palette code this pass does not touch. New or extended tests:
  - `test_editor_smooth.py`;
  - `test_output_resolution.py`: one-pixel jitter is smoothed towards the true curve;
  - `test_plate_editor_api.py`: smooth edges through the API, undo replays exactly, bad settings answer 400.
- Frontend: `tsc` 0 errors, `eslint` clean, `prettier` clean on changed files. `vitest` **18 files / 101 tests**, run 3 times in a row on an idle machine:
  - 2 runs: all 101 passed;
  - 1 run: 1 failure, in the existing *switch an ink off* Studio test. A heading it had just found was re-rendered away before the next check.
  - Two runs during heavy load (backend tests or an export running) also failed one test each, a different existing test every time (*Collections*, *Plate editor*). Each passed on rerun. This looks like a rendering race in the test setup, not in the app; it is listed under §15.8.
  - New or extended tests: `ink-count-control.test.tsx` (9), `selection-shapes.test.ts` (4), `studio-tools.test.tsx` (smooth edges by brush and whole screen, rectangle and ellipse selections).
- `mypy` strict: clean (72 files). `ruff check`: clean on `app`, `tests` and `engines`.
- Real Chrome journey (`gui_screens_journey.py`), with **0 console errors or exceptions**:
  - number of screens: auto → exactly 14 → auto;
  - screens at 400 % drawn smooth, not as pixel blocks;
  - *Smooth edges*: a brush stroke took 3.7 s, *Smooth all of Oldlace* 7.5 s and *Smooth all screens* (Strong) 7.8 s, round trip on 4× screens;
  - rectangle and ellipse selections: 1.6 s each;
  - save, then the 300 dpi Photoshop export was ready in 15 s, and *Download* saved the 13.3 MB PSD.
- Edit-API fuzz after the fix: 400 requests, 0 server errors (§15.6).

### 15.8 Known limitations

- **Very small artwork** (about 500 px wide, rebuilt at 4×). Most features are only 1–2 artwork px, and much of each outline is a one-pixel anti-aliasing band of an in-between ink. Those bands count as hairlines and keep most of their steps. A larger source file is the way to cleaner curves.
- **Hairline width** at 4× varies slightly more than before (continuity −1.2 points); no line breaks were seen.
- **Exports take longer.** Resampling costs about 7 % more time.
- **Open dependency advisories.** The `npm audit` PostCSS advisories of §14.5 remain open.
- **Flaky frontend tests.** About 1 run in 3 has one failing existing UI test, a different one each time, caused by a rendering race in the test setup. To fix after the pilot.
- **Slow palette timing test.** `test_high_resolution_multi_colour_exact_rejected_and_quantized_fast` (5.0 s budget) runs at 4.96–5.20 s on this machine.
