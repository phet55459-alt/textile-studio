# Textile Studio — Architecture & Technical Decisions

This log records architecture decisions required at project baseline, cross-document conflicts detected during Phase 0, and deferred technology spikes. Status values:

- **ADOPTED BASELINE** — Consistent across Master Prompt and specification documents; use unless explicitly changed.
- **CONFLICT — DECISION NEEDED** — Documents disagree; requires user confirmation before Phase 1/UI implementation.
- **PROPOSED — PRE-PHASE DECISION** — Must be settled before the indicated phase begins.
- **DEFERRED SPIKE** — Deliberately kept open until its target phase spike.

---

## ADR-001: Modular Monolith with Asynchronous Processing Workers
- **Status:** ADOPTED BASELINE (`TAD §3.1`, `SRS §2.1`, `Master Prompt §5`)
- **Decision:** Build one FastAPI backend modular monolith (`apps/api`) with clear internal domain boundaries (`auth`, `organizations`, `projects`, `jobs`, `artwork`, `palette`, `separations`, `revisions`, `preflight`, `exports`, `approvals`, `audit`) plus separate worker processes (`apps/workers`) invoking pure Python image-processing modules (`engines/`).
- **Rationale:** Separates CPU/memory-intensive image processing from HTTP requests without premature microservices complexity.

## ADR-002: Proposed Repository Folder Structure
- **Status:** PROPOSED — PRE-PHASE 1
- **Decision:** Adopt the monorepo structure outlined in `TAD §6` and `Master Blueprint §10` (adapted cleanly to the chosen frontend bundler):
  ```text
  textile-studio/
  ├── apps/
  │   ├── web/                    # Frontend application (Next.js or Vite+React per ADR-003)
  │   ├── api/                    # FastAPI modular monolith + Alembic migrations
  │   └── workers/                # Async background task runners
  ├── engines/                    # Pure deterministic image-processing & export modules
  │   ├── palette/                # Exact extraction, quantization, coverage
  │   ├── separation/             # Aligned mask generation, composite reconstruction
  │   ├── editor_ops/             # Brush, erase, fill, connected components, merge/split/recolour
  │   ├── preflight/              # Dimensions, alignment, palette, region checks
  │   ├── exporters/              # PNG, TIFF (configurable), ZIP, JSON/CSV manifest
  │   ├── repeat/                 # [Deferred R2 placeholder only when scoped]
  │   └── color_management/       # [Deferred R3 placeholder only when scoped]
  ├── packages/
  │   └── contracts/              # Shared API schemas / OpenAPI generated TS types
  ├── tests/
  │   ├── fixtures/               # Small deterministic synthetic & approved customer images
  │   └── e2e/                    # Playwright end-to-end tests
  ├── infrastructure/
  │   └── docker/                 # Local Postgres/Redis compose & container specs
  ├── documents/                  # Read-only input specification documents (v1.0)
  └── docs/                       # Living build tracking, ADRs, open questions, traceability
  ```
- **Rationale:** Enforces strict boundary between UI, API orchestration, worker execution, and authoritative deterministic image processing (`NFR-MAINT-002`).

## ADR-003: Frontend Framework — Next.js vs. Vite + React Router
- **Status:** ADOPTED BASELINE (`TAD §5, §6.1`, `Frontend Spec §5.2, §10.1`, `Feature Ticket List TS-010`, `Master Prompt §4`)
- **Resolution:** Master Prompt §4 explicitly defers to the project documents when starting a repository (*"unless the project documents specify otherwise"*). All 5 project specifications (`Master Blueprint §10`, `PRD §9`, `TAD §5/§6.1`, `Frontend Spec §5.2/§10.1`, `TS-010`) specify **Next.js (App Router) + React + TypeScript + Tailwind CSS**.
- **Consequences:** `apps/web/` uses Next.js App Router with TypeScript strict mode, Tailwind CSS, and a clean API client boundary (`services/api-client.ts`) isolating backend HTTP calls from UI components.

## ADR-004: UI Design System & Global TRITON Rule Boundary
- **Status:** ADOPTED BASELINE (`Frontend Spec §8`, `Master Prompt §6`)
- **Resolution:** Global workspace rule `triton-ui-ux` belongs to a separate hospitality/restaurant plugin and is **not** applicable to Textile Studio's B2B industrial prepress domain (no Roman motifs or hospitality serif display themes). Textile Studio uses a restrained, high-contrast neutral workspace palette (`#F8FAFC` canvas, `#FFFFFF` surface, `#0F172A` ink, `#18366F` accessible primary accent) paired with accessible `>=44px` touch targets and keyboard focus indicators (`Frontend Spec §8, §14`), while leaving final customer brand tokens configurable.

## ADR-005: Backend API, Validation, ORM, and Database Stack
- **Status:** ADOPTED BASELINE (`Master Prompt §4`, `TAD §5`, `PRD §9`)
- **Decision:** Python `3.12` + `FastAPI` + `Pydantic v2` + `SQLAlchemy 2.x` + `Alembic` + **Supabase PostgreSQL** (`postgresql+psycopg://...?sslmode=require`).
- **Supabase Security Note:** Because Supabase exposes `public` schema tables via PostgREST (`anon` / `authenticated` keys) by default, all application tables created in `public` must either have **Row-Level Security (RLS) enabled** with restrictive/no public policies or reside in a non-exposed private schema so client traffic goes exclusively through FastAPI RBAC & tenant isolation.
- **Rationale:** Matches the user's Supabase infrastructure while keeping FastAPI/SQLAlchemy/Alembic as the authoritative application and schema-migration boundary.

## ADR-006: Authoritative Deterministic Image Engine
- **Status:** ADOPTED BASELINE (`TAD §3.2, §5`, `SRS §2.1, §4.4–4.6`)
- **Decision:** Use `NumPy`, `Pillow`, and `OpenCV` (`opencv-python-headless`) inside `engines/` on the server/worker side. Exact colour extraction must preserve original pixel values without silent quantization; palette reduction must be an explicit, user-confirmed operation.
- **Rationale:** Browser canvas is strictly a presentation and interaction surface (`Frontend Spec §10.3`); image truth, plate alignment, and revision history belong on the backend.

## ADR-007: Private Storage Abstraction & Key Layout
- **Status:** ADOPTED BASELINE (`Security §6.3, §7`, `TAD §5, §14`)
- **Decision:** Define a `StorageBackend` interface supporting local filesystem storage for development (`STORAGE_BACKEND=local`) and private S3-compatible / **Supabase Storage** private buckets (`STORAGE_BACKEND=s3`) for staging/production. Use opaque organization-scoped object keys (`organizations/{org_id}/jobs/{job_id}/...`) and never expose raw storage paths, service-role keys, or public URLs.
- **Rationale:** Enables zero-dependency local testing while leveraging private Supabase Storage buckets with short-lived backend-authorized signed downloads.

## ADR-008: Background Queue & Worker Implementation (Celery vs. Dramatiq)
- **Status:** PROPOSED — DECISION NEEDED BEFORE PHASE 1/4
- **Context:** `TAD §5, §23` leaves `Celery vs Dramatiq` as an open technical spike; `PRD §9` suggests `Redis + Celery`. Local environment currently lacks Docker and `redis-server`, and development is on **Windows 11**.
- **Consideration:** Celery has historically limited/unsupported multi-process pool support on native Windows (`--pool=solo` or `threads` workaround), whereas Dramatiq (or a clean task-dispatcher abstraction supporting Redis-backed workers in Linux/Docker and an in-process async/threadpool dev runner on Windows) keeps Phase 1–3 development unblocked without Docker.
- **Recommendation:** Define an internal `TaskQueue` interface in Phase 1 (`ProcessingRun` DB state + dispatcher), and select **Dramatiq** or **Celery** (with explicit Windows dev runner documentation) before Phase 4.

## ADR-009: Canvas Rendering Library (Konva.js vs. Fabric.js)
- **Status:** DEFERRED SPIKE — REQUIRED BEFORE PHASE 6
- **Context:** Both `SRS §10 #10` and `TAD §23` require a short technical comparison between `Konva.js` (via `react-konva`) and `Fabric.js` on pixel-aligned raster masks, layered composite previews, zoom/pan to pixel grid, and preview proxy performance on large textile images.
- **Recommendation:** Keep Phase 5 preview rendering simple (layered HTML5 Canvas / ImageBitmap / Konva read-only prototype) and conduct a focused comparison spike with large synthetic fixtures before locking the Phase 6 interactive brush/selection implementation.

## ADR-010: Authentication Provider & Session Mechanism
- **Status:** ADOPTED BASELINE — SUPABASE AUTH (Details in `OQ-AUTH-01..03`)
- **Context:** User confirmed **Supabase** for authentication, database, and storage.
- **Decision:** Integrate **Supabase Auth** (`users.external_subject` stores the Supabase user `sub` UUID, `users.auth_provider` maps external IdP / Supabase identity) while FastAPI remains authoritative for **organization membership, 5-role RBAC, tenant isolation, and audit events** (`Security §3.4, §6.2`).
- **Security Constraints:** Never trust client-supplied organization IDs or roles; verify Supabase JWT signatures (JWKS / HS256 secret server-side) or server-managed HTTP-only session cookies; enforce immediate membership/session invalidation checks against `organization_memberships.status` on every protected API request; never expose `SUPABASE_SERVICE_ROLE_KEY` to `apps/web`.

## ADR-011: Edit History, Snapshots & Revision Immutability
- **Status:** ADOPTED BASELINE (`TAD §8.2–8.3, §11.3`, `Security §10`)
- **Decision:** Store original uploaded assets as immutable blobs verified by SHA-256 checksum. Represent edits on a working revision as sequential `EditOperation` records with undo/redo cursor tracking and periodic plate-state snapshots (for bounded replay latency), and lock `Approved` revisions against in-place mutation (subsequent edits must fork a new working revision).

## ADR-012: Configurable Extension Points for Unconfirmed Production Rules
- **Status:** ADOPTED BASELINE (`Master Prompt §2`, `SRS §1.5, §10`)
- **Decision:** Do not hardcode trapping, underbase/ground, halftone, positive/negative polarity, fixed DPI, fixed screen limits, or factory-specific naming in MVP code. Isolate format-specific output behind `exporters/` adapters (`PNG`, configurable `TIFF` behind explicit parameters, `ZIP`, `JSON/CSV` manifest) and store job/revision processing parameters in typed JSON schemas linked to `algorithm_version`.

## ADR-013: Package Managers in Local Environment
- **Status:** PROPOSED — PRE-PHASE 1
- **Context:** `npm 10.9.2` (Node v22.17.0) and `pip 26.3` (Python 3.12.6) are available; `pnpm` and `uv` are not installed.
- **Recommendation:** Use standard Python `.venv` + `pyproject.toml` (with pinned lock/requirements) for backend/workers/engines, and `npm` with `package-lock.json` for `apps/web` unless the user prefers installing `pnpm` / `uv`.

## ADR-014: Authoritative Phase 8 Colour Separation & Matching Rules (`SRS FR-SEP-001..011`)
- **Status:** ADOPTED BASELINE (`Phase 8`, `SRS §4.5`, `TAD §7.4–7.5`, `ADR-012`)
- **Decision:** Implement `engines/separation/` as a deterministic, request-independent binary mask generation (`MaskRepresentation.BINARY`, lossless grayscale `"L"` PNGs with pixel values `0` and `255`) and composite reconstruction engine supporting:
  1. One aligned plate mask per **selected** entry (`is_selected = True`) in a **confirmed** palette (`is_confirmed = True`), matching immutable source dimensions `(width, height)` with uniform origin `(0, 0)`.
  2. Explicit pixel-to-palette matching rule recorded on every `SeparationSet`:
     - `"exact_rgb"`: assigns visible pixels cleanly on exact normalized RGB equality (or within optional CIE L\*a\*b\* tolerance cutoff `tolerance_delta_e > 0`, leaving unmatched edge/other pixels unassigned `0`).
     - `"nearest_cielab"`: deterministically partitions all visible pixels to the closest selected entry in CIE L\*a\*b\* (`CIE76` Euclidean `argmin` with deterministic `sort_order` tie-breaking), optionally excluding pixels strictly exceeding `tolerance_delta_e`.
  3. Configured alpha/background exclusion (`ignore_transparent`, `alpha_threshold`): pixels below `alpha_threshold` when enabled are masked `0` across all plates and transparent in composite reconstruction.
  4. Revision non-overwriting: generating separations creates a fresh `Revision` (`revision_number = max + 1`) linked via `parent_revision_id` and stores newly keyed private blobs (`AssetType.PLATE_MASK`, `AssetType.COMPOSITE_PREVIEW`).
  5. Strict scope exclusion (`ADR-012`, `OQ-PROD-09`): Phase 8 separation outputs generic aligned masks with **zero trapping, white underbase, halftone screening, RIP rules, or press polarity defaults**.

## ADR-015: Phase 9 Plate Viewer, Affine Canvas & Non-Destructive Edit Architecture (`SRS FR-EDIT-001..015`)
- **Status:** ADOPTED BASELINE (`Phase 9`, `SRS §4.6`, `TAD §8.1–8.4`, `ADR-011`)
- **Decision:** Implement focused three-column prepress plate inspection and editing over the generated Phase 8 separation baseline:
  1. **Unified Origin `(0, 0)` Affine Viewport Stage (`canvas-utils.ts`, `PlateEditorWorkspace`):** All composite, tinted plate, binary mask, source overlay, connected-region highlight, and capped-DPR live stroke preview layers render inside a single synchronized `transform-origin: 0 0` container (`translate3d(panX, panY, 0) scale(zoom)`), guaranteeing zero per-plate misalignment across Fit, `100%`, Zoom (`25%..1600%`), Pan, and pixel-grid inspection (`image-rendering: pixelated` at `>=200%`).
  2. **Non-Destructive Working Drafts & Snapshot Replay (`engines/separation/editor.py`, `plate_editor_service.py`):** First edit on a generated baseline or saved/approved revision automatically forks an unlocked working draft `Revision` with its baseline ZIP snapshot bundle (`AssetType.EDIT_SNAPSHOT`), keeping baseline assets byte-identical. Supported edits (`brush`, `erase`, `fill`, `select_region` / `recolour_region`, `merge_plates`, `split_plate`, `rename_plate`, `update_swatch`) execute deterministically in Python, write sequential `EditOperation` history with periodic ZIP snapshots (`EDIT_SNAPSHOT_INTERVAL=5`), support bounded Undo/Redo replay, reload across refreshes, and commit cleanly via `save-revision` (`REVISION_SAVED`) or revert via `discard-draft`.
  3. **Production-Sensitive Gating:** Geometry-altering morphological adjustments (`dilate`, `erode`, `open`, `close`) remain strictly disabled behind `ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS=false` until factory tolerances are approved.

## ADR-016: Rotary-Screen Spot Separation Core, Ink Refinement & Production Deliverables
- **Status:** ADOPTED (`2026-12-07`; supersedes the binary path of `ADR-014` and its point 5 "zero trapping" for export deliverables)
- **Context:** Measured against synthetic designs with a known ink per pixel (`engines/benchmarks/ground_truth.py`: anti-aliased paisley, tonal floral, 1.1–1.5 px pinstripes, 16-ink dot fields; PNG / JPEG q70–85 / scanner noise / fabric texture), the previous per-unique-colour nearest-ink matching left thousands of stray 1–15 px islands per design (each one would be engraved), broke hairlines on JPEG/scan input (18–47 % continuity), and defaulted quantized palettes to overlapping soft-alpha masks that cannot be engraved on a rotary screen.
- **Decision:**
  1. **Binary `nearest_cielab` separation runs through `engines/separation/spot_separation.py`.** Steps: JPEG 4:2:0 chroma restoration (guided filter on luma) → noise estimate and adaptive bilateral denoise → confident "core" pixels (flat, near one ink in absolute or relative terms) → per-pixel locally present inks (3 px) → blend-aware two-ink explanation of edge pixels (alpha projection in sRGB, ΔE residual through the Lab Jacobian, neighbourhood-spread plausibility) with halo suppression → contrast-sensitive Potts smoothing (ICM) → hairline/dot ridge recovery → evidence-based minimum-feature cleanup (islands and pinholes below `min_feature_px` merge unless their colour evidence is strong) → confidence map. Processing is tiled (1024 px + 24 px overlap). Every visible pixel goes to exactly one screen.
  2. **Grayscale soft masks remain available** (legacy path) for on-screen review and halftone workflows. The API and UI default is now **binary 1-bit screens** with a **4 px minimum engravable feature** (`0/2/4/8/16` selectable).
  3. **Quantized palette analysis adds one EM refinement step** (`_refine_quantized_inks`): separate a ≤2 MP proxy with the spot core, then re-estimate every unlocked ink as the trimmed mean of its screen's eroded interior. Locked inks never move, and refinement never merges two inks. Coverage is recounted from the separation.
  4. **Export deliverables gain rotary production options:** a 1-bit TIFF per screen (CCITT G4 / LZW / none, ink black or white, embedded DPI; `ENABLE_TIFF_EXPORT` now defaults to `true`), and **trapping** (`trap_px` 0–16: each lighter ink spreads under darker neighbours by L\*, the darker screen keeps its exact shape, background never grows). Trapping is applied to deliverables only; the saved separation stays knock-out and editable.
  5. **Preflight gains rotary checks:** `PF-OVERLAP-001` (pixels on more than one screen in a binary separation), opt-in `PF-REPEAT-001` (straight / half-drop seam continuity; off by default for placement prints, `PREFLIGHT_CHECK_REPEAT_SEAMS`), and `PF-SCREEN-001` (vertical repeat vs screen circumference, `PREFLIGHT_SCREEN_CIRCUMFERENCE_MM` or per request).
  6. `SEPARATION_ALGORITHM_VERSION` is bumped to `3.0.0`, quantized palette version to `2.1.0-ink-refined`, export engine to `1.3.0` and preflight to `1.1.0`, so earlier revisions remain traceable.
- **Consequences:** See `docs/QA_REPORT.md §7` for measured before/after results. Known limits: an ink that only exists as hairlines in a heavily compressed JPEG cannot be recovered exactly (the encoder discarded its colour), and tone-on-tone veins thinner than 2 px need operator review in the Plate Editor.

## ADR-017: Evidence-Driven Ink Discovery & Automatic Ink Count
- **Status:** ADOPTED (`2026-12-07`; extends `ADR-016` point 3)
- **Context:** With the true ink count given, separation accuracy was limited by palette discovery: clustering merged thin outline and accent-dot inks into neighbours and spent clusters on anti-aliasing blends. The histogram estimate behind *Auto-detect ink count* underestimated badly on complex designs (paisley 8 → 6, tonal floral 10 → 6, 16-ink scan → 8), which meant manual palette work on most real jobs.
- **Decision:**
  1. The spot core now returns a per-pixel **explanation residual**: the ΔE from each pixel to the best single local ink or two-ink blend.
  2. `engines/palette/ink_discovery.py` checks a candidate palette against the artwork on the ≤1 MP refinement proxy:
     - **Add:** pixels in *flat* areas (every 8-neighbour within the noise level) that no ink explains are clustered by mean-shift, and modes with enough pixels become inks. On lossy input a new ink must be ≥ 10 ΔE from existing inks (≥ 6 on clean input), because JPEG shifts whole blocks by ~5–8 ΔE. Edge pixels never create inks.
     - **Prune:** an ink keeps its screen only if removing it would leave ≥ max(40 px, 0.03 %) of pixels unexplained. That covers flat pixels with no other ink nearby, and edge pixels that are not a physical mix (linear-light or gamma-space) of two inks that meet there. Blend artefacts and duplicates are pruned. Thin outline inks and accent dots are kept even though they have no flat area. Locked inks are never removed.
     - **Continuous-tone guard:** if more than 25 % of flat pixels are unexplained (gradients, photos), discovery stands down and the clustering palette is kept.
  3. **Fixed ink count:** discovery swaps the weakest inks for stronger candidates and keeps exactly the requested count. **Auto count:** the analyzer asks the quantizer for `1.5 × estimate + 2` inks (max 24), then prunes to the inks that earn a screen.
  4. *Auto-detect ink count* is now the **default** in the palette panel. The API default is unchanged for compatibility.
  5. Quantized palette version: `2.2.0-ink-discovery`.
- **Consequences:** Analysis takes ~5–10 s per design instead of ~3–5 s. Measured results: `QA_REPORT.md §8`. Known limit: heavily compressed JPEGs with dense fine hatching can gain 1–2 extra screens, because the encoder smears hatching into a flat mixed colour. Review the palette before separating such files.

## ADR-018: Production Output Resolution (300 dpi) with Sub-Pixel Screen Edges
- **Status:** ADOPTED (`2026-12-07`)
- **Context:** Engravers image rotary screens at a fixed resolution (300 dpi minimum for inkjet/wax, often 600–2540 dpi). Customer artwork is often 72–150 dpi, and resampling screens with nearest-neighbour engraves every curve as a staircase of source pixels.
- **Decision:**
  1. Exports take `output_dpi` (default **300**, `EXPORT_DEFAULT_OUTPUT_DPI`; `native_resolution=true` keeps the pixel grid) and an optional `source_dpi_override`.
     - The print size comes from the override, else the embedded dpi, else 72 ppi (the Photoshop/RIP convention).
     - If 72 ppi would exceed `EXPORT_MAX_OUTPUT_MEGAPIXELS` (default 200), a file with no resolution is taken to be at production resolution already.
     - Artwork already at or above the target is never down-sampled.
  2. `engines/separation/resolution.py` resamples the shared **label map**, not individual screens, so screens stay mutually exclusive and in register:
     - A boundary pixel between screens A and B contributes coverage *t* / 1 − *t*, where *t* is its position on the linear-light A–B mixing line. This uses the source artwork's anti-aliasing (JPEG chroma restored first).
     - *t* is clamped to ≥ 0.6, so a pixel always keeps its own screen at its centre.
     - Coverages are interpolated bicubically and resolved by argmax, in 1024 px output tiles.
     - Topology guards: every source pixel centre keeps its screen, and 8-adjacent pixels of 1 px-wide features are bridged, so hairlines never become dotted lines.
  3. Every deliverable is rendered at output resolution: PNG masks, composite, PSDs, 1-bit TIFFs (dpi embedded), and trapping in output pixels. The manifest gains an `output_resolution` section (source and output size and dpi, dpi origin, physical size, method). Export engine version: `1.4.0`.
- **Consequences:** Measured on the ground-truth suite at 4×: pixels correct in the 4 px band around every edge rise from 88.3 % (nearest-neighbour) to 95.9 % on clean art, and by 4–5 points on JPEG. Plain bicubic gains ~1 point. Speed is ~1 s per 10 output MP for resampling, plus PNG/TIFF encoding.


## ADR-019: Print-Ready Photoshop Export (Hard-Edged Ink Layers + One Spot Channel per Screen)
- **Status:** ADOPTED (`2026-12-07`)
- **Context:** Operators open separations in Photoshop to inspect, retouch and output screens. The previous layered PSD was a viewing aid only:
  - anti-aliased layer edges produced soft, semi-transparent borders that do not exist on a screen;
  - it had no spot channels, so it could not be output;
  - the Multichannel PSD had channels but no layers.
  Operators had to choose between a file that looks right and a file that prints right.
- **Decision:**
  1. `build_print_ready_psd` (`engines/separation/psd_exporter.py`) writes one RGB document (ColorMode 3) at production resolution containing:
     - one pixel-registered layer per ink, named `N. Name (#HEX)`, filled with the ink colour, alpha strictly 0/255;
     - a fully locked white **Paper (white)** layer at the bottom;
     - one named spot channel per ink, in screen order: ink colour, solidity 100, kind 2 (spot), `0 = 100 % ink`. Each channel holds exactly the screen that will be engraved.
  2. Ink layers lock position (`lspf` 0x04) to protect registration. The paper layer locks everything (0x07).
  3. Soft (grayscale) plates are resolved to one screen per pixel before writing: the strongest coverage wins, and pixels with less than half total coverage stay paper. A rotary screen either carries ink at a pixel or it does not.
  4. With trapping, layers stack darkest-on-top (`trap_order`). The composite then shows the darker ink where a lighter one spreads under it, while the lighter ink's spot channel keeps the spread.
  5. API `ExportCreate.psd_spot_channels` defaults to **true**. `false` keeps the legacy preview PSD. The engine-level default stays `false` for backward compatibility. The validator requires one spot channel per plate when `psd_spot_channels` is set.
  6. When **every** plate is a binary screen, `build_multichannel_spot_psd` writes the screens exactly, so intentional trap overlap survives into the channels. If any plate is soft, all plates keep the original occlusion knock-out, so the channels never double-ink (guarded by `test_print_ready_psd.py`).
  7. The manifest gains `psd_print_ready` (layers, spot channels, polarity, solidity, `layer_stack`). Export engine version: `1.5.0`.
- **Consequences:**
  - The same pixels appear in the layer, the spot channel and the 1-bit TIFF: 0 mismatches on every verified file (`QA_REPORT.md §9`).
  - The file is about 3 + N channels, so the Photoshop limit of 56 channels caps it at 53 inks (rejected with `PSD_CHANNEL_LIMIT_EXCEEDED`).
  - Opening in Adobe Photoshop Desktop still needs a manual check on the client's machine. Structure is verified by round-trip decoding, not by Photoshop itself.

## ADR-020: Studio UX — Artwork-First, One Step to a Design, Four-Step Workspace
- **Status:** ADOPTED (`2026-12-07`)
- **Context:** Pilot feedback: before seeing a single colour, a user had to pick a workspace, create a project, then create a job (three forms). The job page exposed every engineering control at once. Separation quality could not even be judged because the flow was too hard to get through.
- **Decision:**
  1. **Studio home** (`/dashboard`) is a single drop zone. `createDesignFromFile` (`features/studio/quick-create.ts`):
     - files the design in a default **My Designs** collection, created once and reused;
     - creates the job, named from the file, and uploads with progress;
     - starts automatic ink detection (`quantized`, auto count), then opens the design.
     Projects remain as optional *Collections*. The Workspaces nav item is shown only to people in more than one workspace.
  2. **Design workspace** (`/jobs/[id]`, `DesignWorkspace`) is a canvas plus one side panel and a four-step stepper: *Artwork → Colours → Screens → Export*.
     - Detection auto-starts when artwork exists. Inks are switched off with a checkbox, and the ink count is −/+/Auto.
     - *Looks good — separate screens* confirms the palette and separates in one click.
     - Screens can be soloed as film or hidden.
     - The print check runs automatically.
     - Export has three presets: Photoshop file (recommended), Engraving screens (1-bit G4 TIFF), Everything. Plus a resolution choice (300/600/1200 dpi/Original) and trapping (Off/1–3 px). The download starts automatically.
     - Every advanced tool is still one click away under **Pro tools** (the previous job page, unchanged).
  3. **Visual language:** calm neutral surfaces, a single indigo accent, navigation that recedes (the sidebar folds on the workspace), and the artwork as the hero. It follows published award-winning SaaS patterns: [Awwwards SaaS](https://www.awwwards.com/websites/saas/), [Linear redesign notes](https://linear.app/now/how-we-redesigned-the-linear-ui), [SaaS UI trends 2026](https://www.saasui.design/blog/7-saas-ui-design-trends-2026).
  4. A failed list load always shows an error with **Retry**, never an empty state that claims there are no designs.
- **Consequences:**
  - From a dropped file to a downloaded print-ready PSD takes 4 clicks and about 35 s on a 900×700 design (`QA_REPORT.md §9`).
  - Role permissions are unchanged. Viewers see designs but no drop zone.
  - The old dashboard metrics view is gone from the home page. Its API (`/organizations/{id}/dashboard`) remains for later reporting.

## ADR-021: Complex-Design Accuracy, Artwork Clean-Up Controls and the Rotary Retouch Editor
- **Status:** ADOPTED (`2026-12-07`)
- **Context:** After ADR-020, pilot testing found three gaps:
  - Accuracy was still short on complex designs, mainly fine outlines between two colours in JPEG and scanned artwork.
  - The simplified flow gave no way to steer the processing.
  - There was no way to fix screens by hand where automation falls short.
- **Decision:**
  1. **Thin-structure recovery in the spot core** (`_recover_thin_structures` in `engines/separation/spot_separation.py`). It is on by default (`thin_recovery`, shown in the UI as *Fine-line recovery*).
     - **Candidates.** Every pixel that is not solid ink is tested as *left ink + line ink + right ink*, unmixed in linear light.
       - The side inks are read 2 px away in four directions.
       - The candidate line inks are the three that best match the colour the two sides cannot explain.
     - **Perceptual measure.** Residuals are measured in CIELAB through per-pixel Jacobians.
       - On JPEG 4:2:0 sources chroma is weighted 0.35×, because half-resolution chroma cannot be trusted at 1–2 px.
       - Ink colours are measured again in each tile from its solid pixels, to absorb lighting and scanner drift.
     - **Acceptance.** A pixel joins a line only when all of these hold:
       - it explains the colour clearly better than the two sides alone;
       - its line coverage is at least 0.35;
       - it is not just the anti-aliased ridge between the two sides.
     - **Guards.**
       - *Neighbour support*: a line pixel needs at least 3 same-ink neighbours, or 2 when its coverage is 0.45 or more. This is pruned iteratively.
       - *Off-blend*: an ink within 12 ΔE of a mix of its two side inks is never painted between them, because that is a JPEG blend halo and not a line.
     - **Not used in palette refinement.** `_refine_quantized_inks` only re-estimates ink colours from screen interiors, so it runs the core without this pass (`_INK_REFINE_THIN_RECOVERY`). Skipping it there scored the same or slightly better on the ground-truth benchmark (mIoU 0.801 vs 0.800, worst-screen IoU 0.494 vs 0.489). It also saved 0.4 s on the 400×300 gradient worst case.
  2. **Artwork clean-up and detail controls** on every separation (`SeparationStartRequest`):
     - `denoise`: auto, off, light, medium or strong;
     - `jpeg_repair`: auto, on or off;
     - `smoothing`: 0–3;
     - `detail_recovery`;
     - the existing `min_speckle_px`.

     All of them default to automatic. Each run records what it actually did in `settings_json.input_report`: the measured noise σ, the clean-up level applied, whether JPEG repair ran, and recovery. The Studio shows this report. Options the user changes are kept per design in the browser until a separation made with them arrives.
  3. **Rotary retouch editor** (`features/studio/screen-editor.tsx`, opened from *Screens → Retouch screens*).
     - **Tools:** paint, erase, fill area, lasso (give an area to a screen or clear it), pick screen and clean specks. Also undo and redo, zoom, pan, fit and 100 %, a split comparison with the original, and all / focus / film views. Every tool has a keyboard shortcut.
     - **One pixel, one screen.** Every tool is exclusive: a pixel given to one screen leaves all the others, so rotary printing's rule still holds after any edit. The backing operations in `engines/separation/editor.py` are the `exclusive` brush and erase, `lasso`, the bucket mode of `recolour_region`, and `cleanup`.
     - **Locked screens.** A screen can be locked (`update_swatch` `locked`). No tool changes a locked screen, including fills and clean-up.
     - **Edit lifecycle.**
       - Edits are applied on the server in order, and strokes queue while the user keeps drawing.
       - Edits stay in a working draft until saved as a new revision. Export refuses drafts.
       - Plate ids change when the draft forks, so the editor resolves screens by their position.
       - An edit that changes 15 % or more of the design shows an inline **Undo**.
     - Migration `20261207_0014` adds the `lasso` and `cleanup` operation types.
  4. **Ink controls in the Colours step** (`features/studio/ink-list.tsx`).
     - Each ink can be renamed, set to an exact colour (hex or picker), locked or unlocked, merged into another ink, or removed.
     - The artwork **eyedropper** adds the clicked colour as a new ink, or sets an existing ink to it; either way the ink is locked.
     - A pick within ΔE 2 of an existing ink is refused as a duplicate screen.
     - The server only lets an unlocked ink change colour, be merged or be removed, so these deliberate actions unlock the ink themselves.
     - A collapsible **Separation settings** panel holds the detail and clean-up controls. The Artwork step shows a print-readiness checklist and the image enhancement controls.
  5. **Print check freshness.** Saved retouching keeps the revision id but changes its screens, so the print check now follows the screens' `updated_at`. Export re-checks and retries once if the server answers `PREFLIGHT_STALE`.
  6. **Theme colours accept opacity modifiers** (`tailwind.config.ts`, via `color-mix`). Before this change, utilities such as `bg-surface/95` and `bg-ink/80` generated no CSS at all.
- **Consequences:**
  - Measured accuracy gains are in `QA_REPORT.md §10`.
  - Remaining limit: on JPEG 4:2:0 artwork, an ink that only appears in 1–2 px lines can still be detected 14–27 ΔE off by automatic ink discovery. One click with the eyedropper corrects it.
  - The thin pass adds about 0.35 s per megapixel: 1.9 s on a 5.2 MP design, where it cut pixel error from 2.45 % to 2.10 %. It can be switched off per run.

## ADR-022: Print-Resolution Working Screens for Small Artwork (Separate at Source, Rebuild 2–4×)
- **Status:** ADOPTED (`2026-12-08`)
- **Context:** A pilot user separated a 736×1104 px, 72 dpi JPEG floral design. Zoomed in, the screens showed staircase edges and broken petals.
  - The separation itself had run at the file's own 736×1104 pixels. The preview and the retouch editor showed that map enlarged pixel for pixel, so every artwork pixel became a visible square.
  - The 300 dpi export (ADR-018) already rebuilt edges, but nothing the user saw or retouched did.
  - The user also asked to *improve the image before analysis*, so that ink detection and separation start from better pixels.
- **Decision:**
  1. **Separate at the source resolution, then rebuild every screen at a working resolution** (`generate_separation_plates_from_file(processing_scale=…)`).
     - Inks and screens are decided on the file's own pixels, where the colour evidence is.
     - Each screen is then rebuilt at k× with the anti-aliasing-guided label upscale (`upscale_label_map`, ADR-018). On JPEG 4:2:0 files the guide is the chroma-restored image.
     - Every pixel still belongs to exactly one screen. Coverage, the printed-look preview and the quality score are computed from the rebuilt screens.
     - The stored separation set is at working resolution, so the preview, the retouch editor, the print check and the PSD/TIFF export all use the same smooth screens.
  2. **Automatic scale** (`choose_processing_scale` in `engines/separation/resolution.py`, mirrored in the Studio):
     - `k = round(3000 / long side)`, clamped to 1–4.
     - If the file declares a real resolution above 96 dpi, k never goes past 300 dpi at the print size.
     - k is lowered until the screens fit `SEPARATION_MAX_WORKING_MEGAPIXELS` (default 12 MP).
     - Examples: 736×1104 → 3× (2208×3312); 1500×1200 → 2×; 2600×2000 and 300 dpi files → 1×.
     - Each run accepts `processing_scale` (`auto`, or 1–4) and records the factor used and the source size in `settings_json.input_report`. The Studio shows it as **Screen resolution** (*Auto k× / Original / 2× / 3× / 4×*) with the resulting pixel size.
  3. **The print size does not change.**
     - The export plan treats the source DPI as `embedded × k` (`source_pixel_scale`), so the print size is the same as before and the export rebuilds only from the working size up to 300 dpi.
     - The print check accepts screens that are an exact 1–4× multiple of the artwork. Its tiny-speck rule and DPI rule scale with k (`2·k²` px, effective DPI = embedded × k).
     - Retouch sizes stay in artwork pixels: the brush and the clean-specks size are multiplied by k. The brush limit (`EDIT_MAX_BRUSH_SIZE_PX`) is now 256.
  4. **Rejected after measurement** (`QA_REPORT.md §11`):
     - *Enhancing the image before ink analysis*, either chroma restoration plus edge-preserving denoise or chroma restoration alone. Detected inks moved further from the true inks (mean ΔE 2.82 → 3.36–3.60, worst 11.7 → 15.7–17.2), and the worst screen got worse (IoU 0.494 → 0.419 with denoise, 0.482 with chroma restoration alone). Analysis therefore stays on the original pixels and repairs JPEG and noise internally, where it can weight the evidence.
     - *Upscaling the image first and then separating*, with bicubic or linear-light bicubic interpolation. Interpolation invents blend colours between inks, which then compete for pixels: worst-screen IoU fell to 0.39–0.43 and hairline recall to 60–78 %, against 0.564 and 87.3 % for the rebuilt screens.
     - *Extra edge smoothing or a minimum own-coverage rule on the rebuilt screens*: changes stayed within ±0.1 % pixel accuracy, so they were left out.
- **Consequences:**
  - Measured against ground truth at print resolution (3×): pixel accuracy rose from 95.63 % to 96.83 % with the true inks, and mean IoU from 0.775 to 0.822 (`QA_REPORT.md §11`). Edges in the preview and editor are smooth contours instead of pixel steps.
  - Small files take longer and use more memory. On the reported design, separation at auto 3× took 22 s in the Studio (29 s in an engine-only run on a loaded machine), against 17 s at 1×. In the engine, a brush edit takes 0.84 s at 7.3 MP against 0.17 s at 1×; through the API it is about 1.1 s. The stroke preview is still drawn at once. *Original* restores the old behaviour for a run.
  - Remaining limit: detail smaller than one source pixel, and real texture such as fabric weave or brush marks, cannot be recovered from a small file. A larger original remains the best input.

## ADR-023: Splinter-Free Rebuilt Screens, Print-Size Speck Check, Studio Progress and In-Place Help
- **Status:** ADOPTED (`2026-12-08`)
- **Context:** A QA pass over the whole Studio after ADR-022 found:
  - On the reported 736×1104 floral, the 3× rebuild produced about 2.5× more tiny specks than the 1× screens. 1,360 of 2,060 were splinters: slivers the edge placement split off a neighbouring shape, not features of the artwork.
  - The print check flagged "tiny speckles" on all 8 screens, once per screen. It still used the old screen names and a fixed pixel threshold, so a 72 dpi file rebuilt at 3×, whose 1–2 px details print at 0.35–0.7 mm, was told it had dust.
  - Every design card read *Draft*, because the review status only changes in Pro tools. The *Exported* filter missed designs that had been exported in the Studio.
  - Buttons, choices and checkboxes had no description of what they do.
  - Pressing Ctrl+Z twice quickly undid only one step.
- **Decision:**
  1. **Clean the rebuilt screens** (`_clean_fragments` in `engines/separation/resolution.py`, run after `_preserve_topology`).
     - Every piece of a screen up to 2·sx·sy output pixels is checked against the source label map. A piece that no source pixel centre lands in, or that is a smaller copy of a feature already kept elsewhere, is given to the most common ink in the ring around it.
     - A source feature whose only piece is smaller than one source pixel grows into a rounded block, so a real 1-pixel dot survives. Its corners are left alone, so a diagonal bridge to a neighbour is never cut.
     - Two passes, at a cost of 0.8 s on a 7.3 MP rebuild.
  2. **Judge specks by printed size** (`engines/separation/preflight.py`).
     - Speck limit = 2·(source dpi × scale / 300)² px, with source dpi = embedded DPI, else the preflight target DPI, else 300. That is about 0.12 mm across, the smallest dot a rotary screen holds. When the limit is under 1 px, the check is skipped.
     - All screens are reported in **one** note (`PF-SPECKLE-001`): *Specks too small to engrave (under about 0.12 mm) on N screen(s): Name (count), …*, with the fix (*Clean specks* in Retouch, or *Smallest detail kept: Clean*).
     - Files without an embedded DPI get the stricter production DPI here, while export assumes 72 dpi. The check errs towards warning.
  3. **Studio progress on every design** (`JobSummaryRead.progress`).
     - Values: `new`, then `colours_confirmed`, then `screens_ready`, then `exported`. They come from the confirmed palette, the separation sets and the successful exports, read in three batched queries per page.
     - `GET /jobs?progress=…` (repeatable) filters with the same rules as `EXISTS` conditions.
     - Design cards show the next step (*Artwork added*, *Inks chosen*, *Screens ready*, *Exported*). A review status (*In review*, *Approved*, *Archived*) still takes precedence.
     - The Designs filter chips are now *All*, *In progress*, *Screens ready*, *Exported*, *In review* and *Approved*. *Draft* and *Processing* are dropped: one meant almost everything, the other was never set by the Studio.
  4. **One hint system** (`components/ui/hint-layer.tsx`).
     - Any element with `data-tip` (helper `tip(text, {title, kbd, side})`) gets a short description after 450 ms, or at once while another hint was just showing. Keyboard focus shows it too.
     - The hint flips to stay on screen, never shows for touch, hides on press, scroll, Esc or typing, and is linked with `aria-describedby`.
     - Every Studio button, choice, checkbox, slider and sidebar item has one. The older collapsed-sidebar tooltip is replaced by it.
  5. **Undo and redo are counted through the edit queue** (`projectUndoRedo` in `screen-editor.tsx`). Edits, undos and redos run in order, one at a time. Availability is projected over the queued work, so each Ctrl+Z counts even while the previous one is still on its way to the server.
  6. **Smaller fixes from the same pass:**
     - Export: a help line for *Resolution*. Trapping hints give the real width, for example 2 px ≈ 0.17 mm at 300 dpi. Trapping is applied after resampling, so the same px value is 4× thinner at 1200 dpi.
     - The export button says why it is disabled.
     - Every page has its own tab title, and design and collection pages use the design or collection name.
     - The mobile stepper shows the current step's name, and Pro tools has an accessible name on mobile.
     - The duplicate *Advanced plate tools (Pro)* link is removed.
     - Login and registration have a show/hide password control.
- **Consequences:**
  - Same accuracy, far fewer specks. At 3× with the true inks, pixel accuracy (96.83 %) and mIoU (0.822) are unchanged. Islands fall from 575 to 253 and pinholes from 147 to 32. On the automatic path they fall from 1228 to 516 and from 153 to 24. Hairline recall moves by 0.2 points.
  - On the reported design through the live app, specks of 18 px or less drop from 1,553 to 418, and the print check passes 8 of 8 checks instead of raising 8 notes (`QA_REPORT.md §12`).
  - Not done, by choice: Pro tools (review and approval, exact separation, revision history, activity log) is kept as it is, because it holds workflows the Studio does not have.

## ADR-024: Smooth (Anti-Aliased) Edges on the Print-Ready PSD Layers, Exact Hard Screens in the Channels
- **Status:** ADOPTED (`2026-12-08`)
- **Context:**
  - Opened in Photoshop at 500 %, the print-ready PSD (`ADR-019`) showed the outlines of the reported floral as pixel steps, while the original artwork looked smooth.
  - The steps are single output pixels: 0.085 mm at 300 dpi. The screens themselves are right. The rebuilt outline already matches the ground truth (perimeter ratio 0.996, `ADR-022`), and a rotary screen either carries ink at a pixel or it does not. The original looks smooth only because its edge pixels are colour mixes (anti-aliasing).
  - Smoothing the screens themselves was measured and rejected: it added islands and pinholes and lost hairlines.
- **Decision:** smooth only what is looked at, never what is engraved (`_soft_layer_alpha` in `engines/separation/psd_exporter.py`, `build_print_ready_psd(soft_layer_edges=True)`).
  1. Each ink layer's staircase outline is smoothed (Gaussian, σ = 1.5 output px, 0.13 mm at 300 dpi). Each pixel's coverage by the smooth outline is taken from its signed distance to it.
  2. **One rule keeps every layer exact: alpha ≥ 128 exactly on the screen, alpha ≤ 127 everywhere else.** A layer at 50 % (Photoshop's threshold, or *Select ▸ Layer transparency* at 50 %) is the screen, pixel for pixel.
     - Outside its screen, a layer draws its coverage (under 50 %) only where it lies above everything covering that pixel. So the soft edge falls on the ink or paper actually beneath it, never on white.
     - Inside, where the smooth outline cuts a pixel the layer tops, the neighbour's share is shown:
       - paper: by lowering alpha, never under 128;
       - a lower ink: by blending the layer colour toward it, with alpha staying 255, so no white fringe can appear;
       - an upper ink: that ink draws its own soft edge.
  3. Only staircase steps are softened, and fine detail keeps hard edges.
     - Inside a screen, a pixel is softened only if it lies within 2 px of a notch in the outline, and only where the feature is at least about 7 px wide (local distance to the background ≥ 3.5 px).
     - Outside, a pixel is softened only if it lies within 2 px of a step's corner, and never inside a gap narrower than about 5 px (local distance to the ink < 2.5 px).
     - So these stay exactly as engraved:
       - straight edges on the pixel grid;
       - real corners: squares, L-shapes, stripe ends;
       - the insides of dots up to 7 px across and of lines under about 6 px (0.5 mm at 300 dpi), whose outer steps are still smoothed;
       - gaps under about 4 px.
     - Measured on test shapes: squares of 2–20 px, L-shapes, round dots of radius ≤ 3 px, diagonal lines of 1–4 px and diagonal gaps of 1–4 px get no inside softening and no fill. Larger round dots and slopes are anti-aliased as a smooth outline would be (alpha down to 131–162 inside, up to 93 outside on a 1/3 slope).
  4. **Spot channels, 1-bit TIFFs and every other production file are unchanged.** They are the hard screens, byte for byte. The composite stored in the PSD is the exact normal-blend stack of its layers.
  5. Optional: `ExportCreate.psd_soft_layer_edges` (default `true`) is recorded in the manifest. `false` gives the previous hard layers, each pixel-identical to its screen.
  6. Processed in 1,024-row strips with a halo, so memory is bounded by strip size on large canvases.
  7. Smooth layers carry the ink colour across their whole box (Photoshop ignores colour where alpha is 0), so their colour rows are constant. This makes them small and fast to encode, and no dark fringe can appear if a layer is resampled. The PackBits encoder copies literal spans as slices instead of byte by byte: about 2× faster, byte-identical output.
- **Consequences:**
  - On the reported design (job `1c7b28d1`, 2475×4267, 9 inks), the PSD looks smooth when zoomed in: 2.1 % of composite pixels change, all on outlines.
  - All 9 spot channels are byte-identical to before. Every layer at alpha ≥ 128 equals its screen. The layer stack composites to the stored composite with zero difference (`QA_REPORT.md §13`).
  - The PSD is slightly smaller (14.7 → 14.3 MB). Building it takes about 15 s instead of 7 s on that design (one step of the export).
  - Prepress users who build films from layer transparency must threshold at 50 %, which Photoshop's *Threshold* and most RIPs do by default. The spot channels and TIFFs need nothing.

## ADR-025: Reliable Large Exports, Finer Retouch Controls and API Hardening Before Pilot Testing
- **Status:** ADOPTED (`2026-12-08`)
- **Context:** In the customer demo, a Photoshop export "wasn't downloading". Reproducing it on the same design found a chain of problems, not one bug:
  - The artwork has no resolution saved in it, so export treats it as 72 dpi. At 300 dpi, its 1910×3294 px become 7958×13725 px (109 MP, 67 × 116 cm), a 188 MB PSD that took 7 minutes or more to build. Nothing on screen said so before the click.
  - When the file was finally ready, the page started the download by itself. Browsers block a download that starts minutes after the click, and silently block a second download the page starts on its own.
  - Leaving and re-opening the export step lost track of the running export, so pressing the button again started a duplicate. The elapsed timer read about 5½ hours because SQLite returns timestamps without a timezone, and the browser read them as local time (IST).
  - The customer also asked for finer manual retouch controls, and for a QA and security pass before handing the app over for testing.
- **Decision:**
  1. **Say the size before the click.** `GET /jobs/{id}/exports` returns `resolution_inputs`. The export step works out the output size exactly as the server does (`planOutput` in `features/studio/export-resolution.ts`, a mirror of `plan_output_resolution`) and shows pixels, megapixels and print size.
     - It warns when the resolution is assumed, and flags outputs of 50 MP or more as large.
     - An *Artwork resolution* control (from the file, 72/150/200/300 dpi or a custom value) sends `source_dpi_override`.
     - A resolution over the server's megapixel limit disables the button with the reason, instead of failing after the click.
  2. **Make big exports fast and visible.**
     - The soft PSD layers are built in 128 px tiles that skip empty and full tiles, with the same bytes as before.
     - PackBits planes are validated in a vectorised pass and decoded by Pillow. Binary masks are packed once and reused.
     - Ink counts come from the resampling pass.
     - The engine reports stages (`resampling_screens`, `building_photoshop_layers`, `writing_tiff_screens`, `packing_zip`, `verifying_files`, …). The run stores them, throttled to one write every 2 s, as a 50–85 % progress value and a stage name. The UI shows both with the elapsed time.
     - Each progress write is also a heartbeat, so an export is only declared lost after `EXPORT_STALE_AFTER_SECONDS` (default 600) without one.
  3. **Never lose or duplicate an export.** The export step picks up a queued or running export for the revision when it opens, including after a reload. A second identical request (same revision, format and settings) while one is in flight returns the running export. Stale runs are reconciled first, so a lost run never blocks a new one.
  4. **Downloads the browser always allows.**
     - The ready file's *Download* is a real link to a signed URL, fetched in advance and renewed before it expires. A click on it is the user's own download.
     - If the link has lapsed (for example, the computer slept), the click fetches a new one first.
     - The page downloads by itself only when the export finishes within 45 s of the click, and only if it has not already started a download. Otherwise it says *… is ready. Click Download.*
  5. **Timestamps are always UTC-aware.** `UtcDateTime` in `app/db/base.py` replaces `DateTime(timezone=True)` on every column. It stores UTC and marks values read back as UTC on every database, so the API always sends an offset (`…Z`).
  6. **Finer retouch controls** (rotary-exclusive, locked screens never change):
     - **Line weight** (`W`): thicken or thin a screen by 1 px up to the separation's morphology limit (5 px by default), optionally only against one neighbouring screen or bare fabric. Thinning keeps each line's centre, so thin lines never break. Exclusive morphology no longer needs `ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS`, because it cannot create overlaps.
     - **Paint over** (brush, fill, lasso): change only pixels that currently belong to a chosen screen or to bare fabric (`only_over_plate_id`).
     - **Straight-line lasso**: click the corners; Enter or a double-click closes it, Backspace removes the last corner, Esc cancels.
     - **Shift+click** draws a straight stroke from the end of the last stroke, with a guide line while hovering.
  7. **API hardening found by the QA pass:**
     - Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` and a `default-src 'none'; frame-ancestors 'none'` CSP (`/docs` excepted). HSTS is sent when cookies are secure.
     - `Content-Disposition` is built by `attachment_disposition` (`app/api/responses.py`): an ASCII `filename` plus the real name in RFC 5987 `filename*`. A source file named in Hindi, Gujarati, or with a curly quote or en dash used to make its download fail with a 500.
     - A download token with non-ASCII characters now gets 401 instead of a 500.
     - Storage backends open and check a file before a download starts streaming. A lost file is a clean 404 (a storage outage a 503) instead of "200 OK" followed by a broken transfer. The download is audited only after the file has opened.
     - `.gitignore` ignores every `.env.*` except `.env.example`.
- **Consequences:**
  - The demo's 109 MP Photoshop file builds in about 2.6 minutes on an idle machine (previously 7 minutes or more). A 6.3 MP file at the artwork's real 300 dpi takes 15 s.
  - In a real Chrome, using real mouse clicks: the running export survived a reload with the button kept busy, nothing downloaded unasked, and one click on *Download* saved the 188 MB PSD. Its SHA-256 matches the server's record (`QA_REPORT.md §14`).
  - A fuzz run of 16,560 hostile requests over all 91 API routes produced no server errors.
  - Separation output is unchanged. The ground-truth benchmark gives the same 97.00 % pixel accuracy and 0.801 mIoU. Every PSD layer at ≥ 50 % equals its spot channel, and every TIFF screen equals the same spot channel.
  - Open item: `npm audit` reports advisories in the PostCSS copy bundled inside Next.js. It only processes the app's own CSS at build time. The fix is a major Next.js upgrade, planned after the pilot.

## ADR-026: Chosen Number of Screens, Stair-Free Enlarged Edges, Smooth Edges and Shape Selection Retouch
- **Status:** ADOPTED (`2026-12-08`)
- **Context:** After the pilot hand-off build (`ADR-025`) the customer asked for three things:
  - **Number of screens.** Keep the automatic ink count, but also let the user type exactly how many screens to separate into. The old −/+ buttons re-ran detection on every click and never said whether a count was automatic or chosen.
  - **Smooth curves.** Curves in the Photoshop file still showed pixel stair steps. The demo artwork has no saved resolution, so a 300 dpi export enlarges its screens 4.17×. Every one-pixel wobble in a separated outline was enlarged faithfully into a 4-pixel step: the enlargement pinned every source pixel centre to its screen. The soft PSD edges of `ADR-024` (σ 1.5 output px) are far smaller than those steps.
  - **More manual retouch control** to make the screens perfect.
- **Decision:**
  1. **Number of screens** (Colours step, `features/studio/ink-count-control.tsx`). *Auto* finds every distinct ink, as before. *Set number* shows a whole-number box (2–24) with −/+ buttons. Typing never starts a detection; Enter or *Separate N* does, with `target_colour_count = N`, and the engine returns exactly N inks. A status line says which applies (*Auto found 16 inks.* / *Separated into exactly 14 inks, as you set.*), read from `palette.settings_json.auto_colour_count`. The same control appears before the first detection.
  2. **Stair-free enlargement** (`upscale_label_map` in `engines/separation/resolution.py`; used by every export and by the print-resolution rebuild of small artwork):
     - Before bicubic resampling, every screen's coverage is smoothed with a Gaussian of 0.8 source px (`_EDGE_SMOOTH_SIGMA`). One-pixel jitter melts into the curve it approximates; straight edges stay put.
     - **Hairlines** are pixels that no 2 × 2 block of their own screen covers (one-pixel lines, line ends, single-pixel diagonals), plus specks and pinholes of 6 px or less, for every screen and for bare fabric. They and their immediate surroundings get only light smoothing (σ 0.4, `_HAIRLINE_SIGMA`). Their source pixel centres stay pinned and thin features are still bridged (`_preserve_topology(pin=…)`), so nothing can thin away or break. Elsewhere a smoothed outline may pass a source pixel centre by a fraction of a pixel.
     - The source window around each output tile grew from 3 to 8 px (`_SRC_PAD`), enough for the blur, so tiles join without seams.
     - Chosen by a 4× ground-truth benchmark of variants, not by eye alone. Treating every narrow piece as removable jitter, or smoothing more strongly, cost up to 18 points of hairline continuity.
  3. **Smooth edges retouch tool** (`S`, operation `smooth`). Its *Brush* mode smooths outlines under a stroke; *Smooth all of {screen}* / *Smooth all screens* smooth everywhere. Strength *Light / Medium / Strong* = 0.8 / 1.5 / 2.5 artwork px (scaled to the screens' resolution, at most 12 screen px). Scope is the active screen or all screens.
     - Engine: `smooth_label_edges` in `engines/separation/editor.py`. It works on the shared label map: each screen and bare fabric is blurred, and each pixel goes to the strongest. So the screens stay an exact partition. With one screen in scope, a pixel only moves to or from that screen. Locked screens neither lose nor gain pixels.
     - *Keep fine lines and dots* (default on) leaves untouched every piece narrower than about twice the strength that stands alone or is at least 3× that width long (a real hairline, dot or rule). Short bumps and notches stuck to a thick shape are what gets smoothed.
     - Stored as edit history like every exclusive tool (undo, redo, replay; a snapshot after each). Migration `20261208_0015` adds `smooth` to the operation constraint. It does not need `ENABLE_PRODUCTION_SENSITIVE_PLATE_OPS`, because it cannot create overlaps.
  4. **Rectangle and ellipse selections** in the lasso (Shift for a square or circle). They become the existing exclusive `lasso` polygon (`features/studio/selection-shapes.ts`): 4 corners, or an ellipse with a vertex about every 3 px and its extremes exactly on the drag box.
  5. **Sharper previews.** The view-only screens preview draws pixels as blocks only from 800 % zoom (was 200 %), the retouch editor from 600 % (was 200 %). Blocky 2–4× previews read as jagged edges the print files do not have.
  6. **API hardening found by a focused fuzz of the edit endpoint.** A setting of the wrong type (`"size": "big"`), a missing required setting (`recolour_region` without `seed_x`) or an out-of-range value reached the engine as `ValueError` / `KeyError` and answered 500. They now answer 400 `INVALID_EDIT_PARAMETERS`.
- **Consequences:**
  - 4× ground truth (8 cases): pixel accuracy 97.69 → **97.73 %**, edge accuracy 87.56 → **87.93 %**, hairline continuity 78.45 → 77.25 %. Lines are kept (centres pinned, bridged); their exact width at 4× varies a little more. On the demo export, stems and outlines lose their stair steps (`QA_REPORT.md §15`).
  - Separation is unchanged: the ground-truth benchmark gives the same 97.00 % pixel accuracy, 0.801 mIoU, 2734 islands and 57 pinholes. The live 109 MP export passes every check: hard spot channels, one screen per pixel, every layer at ≥ 50 % equal to its spot channel, every TIFF equal to its channel.
  - Resampling costs about 7 % more time.
  - On very small artwork (about 500 px wide, rebuilt at 4×) most features are only 1–2 artwork px, and much of the outline is a one-pixel anti-aliasing band of an in-between ink. Those bands keep most of their steps, because they are hairlines. *Smooth edges* does not fix this either: with *Keep fine lines and dots* on it leaves such detail alone, and with it off it erases thin stems. For such files, a larger source file is the way to cleaner curves.
