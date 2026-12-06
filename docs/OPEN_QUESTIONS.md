# Textile Studio — Open Questions, Conflicts & Risk Register

This document separates immediate engineering blockers from product/production discovery questions (`TS-001`–`TS-004`) and operational security prerequisites. Per source-of-truth rules, unresolved items must **never** be silently guessed in code.

---

## 1. Cross-Document Conflicts Requiring Confirmation

| ID | Topic | Conflict Details | Blocks Phase | Recommended Resolution |
|---|---|---|---|---|
| **CONF-01** | Frontend Stack | **Master Prompt §4** proposes `React + TypeScript + Vite + React Router`. **TAD §5, Frontend Spec §5.2/§10.1, Ticket TS-010, PRD §9** specify `Next.js + React + TypeScript + Tailwind CSS`. | Phase 1 | Confirm **Next.js (App Router)** vs **Vite + React Router** before scaffolding `apps/web/`. |
| **CONF-02** | UI Brand / Theme Rules | Workspace global rule `triton-ui-ux` mandates `#18366F`/`#B89A58`/`#FAF9F5`, `Cormorant Garamond`, and Roman helmet/pizza wheel motifs. **Frontend Spec §8** & **Master Prompt §6** mandate a neutral B2B textile prepress workspace with brand tokens `OPEN`. | Phase 1 | Confirm that TRITON rules do not apply to Textile Studio UI (use neutral accessible prepress tokens). |
| **CONF-03** | Review & Approval UI in R1 vs R2 | **SRS FR-REV-008..011** and **Tickets TS-083/084/114** place review submission & approval/rejection in **P1/R2**, while **FR-PROJ-007** includes `Needs Review`/`Approved` in MVP statuses and **Frontend Spec §7.13/§18** marks pilot review inclusion as `OPEN`. | Phase 2 / 7 | Include `Needs Review` & `Approved` status + revision immutability in core schema (P0), and confirm whether full Reviewer UI (`TS-083/084`) ships in pilot R1 or R2. |
| **CONF-04** | Member Admin UI in R1 vs R2 | **SRS FR-ORG-006** & **TS-093** place member/role management UI in **P1/R2**, while **TAD §12.1** & **Frontend Spec §5.2/§7.14** list `/settings/members` and `GET .../members` in the main navigation map. | Phase 2 | Implement org membership, RBAC enforcement & CLI/seed provisioning in P0; confirm if `/settings/members` UI is deferred to R2 or included as minimal Owner/Admin view in R1. |
| **CONF-05** | TIFF Export in MVP | **TS-071** & **FR-EXP-002** list TIFF plate export as `P0` ("when confirmed by first export contract"), while **SRS §10 #15** lists whether TIFF is needed for pilot as `OPEN`. | Phase 7 | Implement `ExportAdapter` interface with PNG + ZIP + JSON/CSV in P0, plus a configurable TIFF adapter validated once customer contract confirms TIFF encoding (bit depth, compression, single vs multi-page). |

---

## 2. Immediate Technical & Environment Blockers (Pre-Phase 1 / Phase 2)

| ID | Question / Decision | Impacted Phase | Notes |
|---|---|---|---|
| **OQ-ENV-01** | Supabase PostgreSQL (`DATABASE_URL`) connection string & Redis worker setup for local dev. | Phase 2 / Next | User selected **Supabase**. Set `DATABASE_URL` (Session Pooler IPv4 URI + `?sslmode=require`) in `.env` and enable RLS on Supabase `public` tables. |
| **OQ-ENV-02** | Confirm `npm` (installed) vs installing `pnpm` for `apps/web` dependency management. | Phase 1 | `npm 10.9.2` in active use (`package-lock.json` committed). |
| **OQ-ENV-03** | Workspace lives in `OneDrive\Pictures\Desktop\textile studio`. Can `.venv/`, `node_modules/`, and local `storage/` be placed or excluded properly to avoid OneDrive sync locks? | Phase 1 | Large/churning folders inside OneDrive can cause file-lock errors during builds, SQLite/storage writes, and Playwright runs. |
| **OQ-AUTH-01** | Auth flow specifics on **Supabase Auth**: invitation-only vs self-registration, browser token/HTTP-only cookie bridge, MFA for Owner/Admin, and session TTL. (`SRS §10 #5`, `Security §17`) | Auth Phase | Provider decided (**Supabase Auth**); account onboarding, MFA, and cookie/session transport remain to confirm. |
| **OQ-AUTH-02** | Is multi-organization membership + organization switcher enabled in MVP R1? (`SRS §10 #6`, `Frontend Spec §18`) | Phase 2 | Schema will support multi-org (`organization_memberships`); confirm whether UI switcher is needed in R1. |
| **OQ-AUTH-03** | Confirm exact permission matrix (`Scoped` project assignment rules, Designer export rights, self-approval policy `allow_self_approval=False` default). (`Security §4.4, §17`) | Phase 2 | Needed before finalizing backend RBAC policy table and tests. |
| **OQ-TECH-04** | Worker selection: Celery vs Dramatiq (and Windows local dev compatibility). (`TAD §23`) | Phase 1 / 4 | Needs decision or dispatcher abstraction so background tasks run reliably on Windows dev and Linux prod. |
| **OQ-TECH-05** | Canvas selection: Konva.js vs Fabric.js + large-image mask/preview rendering strategy. (`SRS §10 #9–10`, `TAD §23`) | Phase 6 | Conduct short technical comparison before implementing interactive drawing tools. |
| **OQ-TECH-06** | Save / autosave model and operation batching (`SRS §10 #8`, `TAD §12.5`) | Phase 6 / 7 | Explicit Save revision + immediate operation persistence vs client stroke batching with server commit. |
| **OQ-PERF-01** | Initial upload size limit (`MAX_UPLOAD_SIZE_MB`) and image dimension/pixel limit (`MAX_IMAGE_PIXELS`, `MAX_IMAGE_DIMENSION_PX`). (`SRS §10 #3`, `TS-102`) | Phase 6 / 8 | Provisional env-configurable defaults active (`MAX_UPLOAD_SIZE_MB=50`, `MAX_IMAGE_PIXELS=100000000`, `MAX_IMAGE_DIMENSION_PX=20000`, `ALLOWED_UPLOAD_FORMATS=png,jpeg`, `THUMBNAIL_MAX_SIZE_PX=640`); finalize after benchmarking real customer fixtures (`TS-102`). |

---

## 3. Product & Customer Discovery Open Questions (`TS-001`–`TS-004` — Do Not Guess)

These items come from `Master Blueprint §17, §23`, `SRS §10`, and `TAD §23`. They must be kept configurable and **must not** be hardcoded with generic textile assumptions:

| ID | Open Customer / Production Question | Blocks Release / Gate |
|---|---|---|
| **OQ-PROD-01** | Exact first printing process (rotary screen, flat screen, digital textile, etc.) | Pilot Validation / R2 Factory Profiles |
| **OQ-PROD-02** | Target machine or production line identifier | Pilot Validation / R2 Factory Profiles |
| **OQ-PROD-03** | Customer's downstream software / RIP receiving the exported files | Phase 7 Export Contract / Phase 8 Acceptance |
| **OQ-PROD-04** | Exact first export contract: PNG vs TIFF encoding, file naming convention, ZIP folder structure, JSON/CSV manifest fields | Phase 7 Export Finalization |
| **OQ-PROD-05** | Output polarity per plate (positive vs negative) | **Explicitly gated out of MVP until confirmed** |
| **OQ-PROD-06** | Required target DPI, physical print width, and repeat length tolerances | Phase 7 Preflight Rules (`FR-PF-005` optional until set) |
| **OQ-PROD-07** | Typical and maximum colour/screen count per design | Phase 7 / 8 Provisional limits active (`ANALYSIS_MAX_EXACT_COLOURS=256`, `ANALYSIS_DEFAULT_TARGET_COLOURS=12`, `ANALYSIS_MIN_TARGET_COLOURS=2`, `ANALYSIS_MAX_TARGET_COLOURS=64`, `ANALYSIS_DEFAULT_IGNORE_TRANSPARENT=true`, `ANALYSIS_ALPHA_THRESHOLD=1`) |
| **OQ-PROD-08** | Artwork style mix (flat colour, gradients, textures, anti-aliased edges, photographic) | Phase 4 Quantization / Phase 8 Accuracy Benchmarks |
| **OQ-PROD-09** | Trapping / overlap rules and underbase / ground layer requirements | **Explicitly excluded from MVP** (R2 only after validation) |
| **OQ-PROD-10** | Spot-channel naming, ordering, and layered/multichannel PSD requirements | **Explicitly excluded from MVP** (R2 after Photoshop/RIP testing) |
| **OQ-PROD-11** | Repeat types (straight, half-drop, brick, mirror) and seam-continuity criteria | Deferred to R2 (`TS-112`) |
| **OQ-PROD-12** | Colour matching / measurement method (visual swatch, ICC profile, Lab / Delta E) | Deferred to R3 (`TS-121`) |
| **OQ-PROD-13** | Which preflight checks are **blocking errors** vs **warnings** (and whether warning override is permitted/audited) | Phase 7 Preflight Policy |
| **OQ-PROD-14** | Availability of 5–10 representative source artworks + manually approved reference separations + NDA/usage terms (`TS-002`) | Phase 8 Pilot Readiness (`TS-102`, `TS-103`, `TS-104`) |

---

## 4. Security, Privacy & Operational Questions (`Security §17` — Required Before Customer Pilot Data)

| ID | Open Operational / Security Decision | Blocks Milestone |
|---|---|---|
| **OQ-SEC-01** | Storage provider & encryption: **Supabase Storage** (private buckets + S3-compatible/backend-authorized signed URLs). | Upload / Export | Provider decided (**Supabase Storage**); confirm bucket privacy, RLS/policies, and SSE configuration before pilot data. |
| **OQ-SEC-02** | Signed download link expiry duration (shortest practical TTL) | Phase 7 / Pilot Gate |
| **OQ-SEC-03** | Data retention durations for originals, working plates, previews, exports, audit logs, and soft-delete recovery window | Commercial Pilot (`Security §15.5`) |
| **OQ-SEC-04** | Permanent deletion & backup-expiry workflow implementation | Commercial Pilot (`Security §11.2`) |
| **OQ-SEC-05** | Backup frequency, encryption, RPO/RTO targets, and restore-test cadence | Commercial Pilot (`Security §11.3`) — procedure & local parity drill (`verify_backup_restore.py --local-drill`) ready in `docs/DEPLOYMENT.md §9`; schedule & RPO/RTO targets pending operator sign-off |
| **OQ-SEC-06** | Named security incident owner, escalation path, and customer breach notification SLA | Commercial Pilot (`Security §14.2`) |
| **OQ-SEC-07** | Cloud pilot vs private/on-prem deployment requirements (`SRS §10`, `TAD §23`) | Production / Enterprise (runbook & optional Dockerfiles kept vendor-neutral in `docs/DEPLOYMENT.md`) |
| **OQ-SEC-08** | AI artwork training consent policy & UI (must remain absent/disabled in MVP while no AI training exists — `FR-ORG-008`, `TS-094`) | R3 Only |

---

## 5. Risk Register (Security, Migration, Deployment & Data-Loss)

| Risk Category | Risk Description | Likelihood / Impact | Mitigation Strategy |
|---|---|---|---|
| **Security — Cross-Tenant Leakage** | Missing `organization_id` filter in DB query, worker task, or storage download allows Org A to view Org B's confidential artwork. | High / Critical | Enforce tenant scoping in service/repository queries (`organization_id` derived strictly from authenticated membership, never request payload); opaque storage keys; automated cross-tenant tests on every endpoint (`TS-090`, `Security §6.4`). |
| **Security — Untrusted / Malicious Uploads** | Malformed PNG/JPEG triggers decompression bombs (OOM), path traversal in filename, or polyglot payload execution. | Medium / High | Verify magic-byte file signature (not extension), set Pillow `MAX_IMAGE_PIXELS` & stream size caps before full decode, generate UUID storage keys, serve downloads with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`. |
| **Security — Auth / Role Escalation / CSRF** | User supplies higher role or foreign org ID; cookie session vulnerable to CSRF; removed member keeps active session. | Medium / Critical | Server-side membership + role validation per request; explicit CSRF token/SameSite protections if cookie auth is used; server-side session/token invalidation on logout or membership removal; rate limits on auth/upload/export. |
| **Data Loss — Source or Approved Revision Corruption** | Failed processing job, partial edit, or re-run overwrites immutable source file or already-approved revision. | Medium / Critical | Write originals to write-once keys; verify SHA-256 before processing; store outputs under run-specific keys; enforce DB constraints & service guards forbidding edits on `Approved` revisions (`NFR-REL-001/002`). |
| **Migration — Schema Drift / No Rollback** | Uncontrolled manual DB edits or breaking Alembic migrations lose revision/edit history or misalign plates. | Medium / High | All schema changes via reviewed Alembic migrations (`upgrade` + `downgrade` verified); never auto-reset DB; use forward-compatible additive migrations and immutable snapshot metadata. |
| **Deployment — Large-Image Worker OOM / Timeout** | High-resolution textile repeat artwork exhausts API or worker RAM or triggers HTTP timeouts. | High / High | Execute all analysis, separation, preflight, and export asynchronously in worker queues; enforce pixel caps and streaming/chunked checks; benchmark on realistic samples (`TS-102`) before setting production worker memory tiers. |
| **Environment — Local Windows / OneDrive Friction** | Workspace is inside OneDrive and lacks `docker`/`psql`/`pnpm`, risking sync locks or Postgres/Redis setup mismatch between Windows dev and Linux prod. | High / Medium | Exclude `.venv/`, `node_modules/`, `storage/`, and `.pytest_cache/` in `.gitignore` and OneDrive ignore/offload where possible; settle `OQ-ENV-01` before Phase 1 DB/queue setup. |
| **Product — Unvalidated Factory Assumptions** | Generic raster masks treated by user as press-ready positives/trapping without customer verification. | High / High | Display clear non-certification UI notices (`FR-PF-010`, `FR-EXP-011`); gate machine-specific profiles/polarity/trapping out of MVP until `TS-001..003` validation completes. |
