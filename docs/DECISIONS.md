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
