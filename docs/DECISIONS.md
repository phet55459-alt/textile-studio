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
- **Decision:** Python `3.12` + `FastAPI` + `Pydantic v2` + `SQLAlchemy 2.x` + `Alembic` + `PostgreSQL`.
- **Rationale:** Consistent across every document; matches Python `3.12.6` already installed locally and pairs directly with Python image-processing libraries (`OpenCV`, `NumPy`, `Pillow`).

## ADR-006: Authoritative Deterministic Image Engine
- **Status:** ADOPTED BASELINE (`TAD §3.2, §5`, `SRS §2.1, §4.4–4.6`)
- **Decision:** Use `NumPy`, `Pillow`, and `OpenCV` (`opencv-python-headless`) inside `engines/` on the server/worker side. Exact colour extraction must preserve original pixel values without silent quantization; palette reduction must be an explicit, user-confirmed operation.
- **Rationale:** Browser canvas is strictly a presentation and interaction surface (`Frontend Spec §10.3`); image truth, plate alignment, and revision history belong on the backend.

## ADR-007: Private Storage Abstraction & Key Layout
- **Status:** ADOPTED BASELINE (`Security §6.3, §7`, `TAD §5, §14`)
- **Decision:** Define a `StorageBackend` interface supporting local filesystem storage for development (`STORAGE_BACKEND=local`) and S3-compatible object storage (`STORAGE_BACKEND=s3`) for staging/production. Use opaque organization-scoped object keys (`organizations/{org_id}/jobs/{job_id}/...`) and never expose raw storage paths or public URLs.
- **Rationale:** Enables zero-dependency local file storage while preserving strict tenant isolation and seamless migration to private S3 buckets.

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
- **Status:** PROPOSED — DECISION NEEDED BEFORE PHASE 2
- **Context:** `Security §5, §17` and `Frontend Spec §18` mark authentication provider, password vs external IdP, MFA, and self-registration vs invite-only as OPEN.
- **Recommendation for MVP:** Implement local email + Argon2/bcrypt password auth with **HTTP-only, Secure, SameSite cookie sessions** + **CSRF protection** + server-side session revocation table (or short-lived JWT + revocable refresh cookie) so logout, member removal, and role-change revocation work immediately without storing long-lived secrets in `localStorage`. Keep the auth boundary abstracted behind `services/auth/` so OIDC/SSO can be added in R2/R3.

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
