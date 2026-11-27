# Textile Studio — Build Status

**Last Updated:** 2026-11-27  
**Current Phase:** Phase 2 — Database Design, Migrations, and Domain Models (Completed)  
**Overall Project State:** Core 19-table relational data model, centralized enums, Pydantic schemas, Alembic migrations (`0001`–`0002`), development-only seed CLI, and ERD documentation (`docs/DATABASE.md`) complete and verified.

---

## 1. Repository & Environment Audit

### 1.1 Workspace Contents Observed
- `documents/` — All 7 v1.0 specification documents (unchanged).
- `docs/` — Phase tracking (`BUILD_STATUS.md`), architecture decisions (`DECISIONS.md`), open questions (`OPEN_QUESTIONS.md`), traceability (`REQUIREMENTS_TRACEABILITY.md`), and ERD/schema documentation (`DATABASE.md`).
- `apps/api/` — FastAPI modular monolith with:
  - `app/core/`: `config.py`, `enums.py`, `logging.py`, `errors.py`
  - `app/db/`: `base.py`, `session.py`, `check.py`, `seed.py`
  - `app/models/`: `identity.py`, `workspace.py`, `processing.py`, `separation.py`, `quality.py`, `audit.py`
  - `app/schemas/`: `common.py`, `identity.py`, `workspace.py`, `processing.py`, `separation.py`, `quality.py`, `audit.py`
  - `alembic/` & `alembic.ini`: migrations `20261127_0001_initial_schema.py` and `20261127_0002_seed_role_catalog.py`
  - `tests/`: `test_health.py`, `test_errors_and_logging.py`, `test_models_and_constraints.py`, `test_schemas.py`, `test_migrations.py`
- `apps/web/` — Next.js 15 + React 19 + TypeScript (strict) + Tailwind CSS foundation.
- `infrastructure/docker/docker-compose.yml` — Optional PostgreSQL 16 + Redis 7 services.
- `.env.example`, `.gitignore`, `README.md`.

### 1.2 Remaining Infrastructure Deferred to Later Phases
- Auth routes, session/CSRF & RBAC middleware/dependencies (Auth phase).
- `apps/workers/` and `engines/` modules, plus private storage adapters (`local` / `s3`) (Upload / Processing phases).
- Live PostgreSQL `.env` configuration (`DATABASE_URL` not yet set; `postgresql-x64-18` service is running locally).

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
| **Next** | Auth, Multi-Tenancy, RBAC & Audit (`TS-011`–`TS-013`, `TS-090`, `TS-092`) | Session/auth, user profile & org membership, org switcher, 5-role backend RBAC enforcement, immutable audit service, cross-tenant API isolation tests | Phase 2; resolve `OQ-AUTH-01..03` & `.env` `DATABASE_URL` | Pending |
| **3** | Projects, Jobs & Artwork Intake (`TS-014`, `TS-020`–`TS-023`, `TS-091`) | Dashboard, project/job CRUD & reopening, PNG/JPEG magic-byte upload validation, SHA-256 checksum, immutable source storage, metadata extraction | Phase 2 | Pending |
| **4** | Async Pipeline, Colour Analysis & Palettes (`TS-030`–`TS-035`, `TS-100`, `TS-101`) | `ProcessingRun` async lifecycle, exact colour extraction, explicit palette quantization/reduction, locked colours, coverage stats, palette review/merge/rename | Phase 3; resolve `ADR-008` | Pending |
| **5** | Separation Generation & Previews (`TS-040`–`TS-043`) | Aligned per-colour mask/plate generation, shared canvas invariants, composite preview reconstruction, isolated plate preview, 3-column workspace shell | Phase 4 | Pending |
| **6** | Separation Editor & Undo/Redo (`TS-050`–`TS-057`) | Canvas zoom/pan/fit/pixel inspector/checkerboard, brush, eraser, fill, connected-region select, merge/split plates, recolour/reassign, rename/swatch edit, server operation stack + undo/redo | Phase 5; resolve `ADR-009`, `OQ-TECH-06` | Pending |
| **7** | Preflight, Revisions & Export (`TS-060`–`TS-062`, `TS-070`–`TS-074`, `TS-080`–`TS-081`) | Structural preflight checks & export gate, save/reopen revisions & history, PNG + configurable TIFF + composite + JSON/CSV manifests + ZIP bundle, authorized expiring downloads | Phase 6; confirm export parameters (`OQ-PROD-04`) | Pending |
| **8** | Pilot Hardening, Benchmarks & Security Gate (`TS-102`–`TS-104`) | Playwright E2E suite, cross-tenant & upload security tests, large-image memory/runtime benchmarks, reference accuracy comparison, operational readiness gate | Phase 7 + customer fixtures | Pending |
| **9** | Production Workflow Expansion — R2 (`TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`) | Team review/approval UI, revision diff, member management UI, TIFF/PSD intake, factory profiles, validated spot channels, repeat inspection/tiling, batch jobs, validated PSD export | Phase 8 pilot acceptance + R2 customer confirmation | Deferred (R2) |
| **10** | Advanced Textile Platform — R3 (`TS-094`, `TS-120`–`TS-124`) | Colourways & palette libraries, Lab/Delta-E colour management, motif/vectorization, opt-in AI cleanup suggestions, automation/integrations | Phase 9 + explicit customer scope | Deferred (R3) |

---

## 3. Active Blockers Before Next Phase

1. **Database Connection String (`.env` `DATABASE_URL`):** Windows service `postgresql-x64-18` is running, but `.env` / `DATABASE_URL` is not configured yet. Set `DATABASE_URL` in `.env` and run `alembic upgrade head` against PostgreSQL before testing live Postgres API workflows.
2. **Auth & Tenancy Decisions (`OQ-AUTH-01..03`):** Confirm password/cookie+CSRF vs external IdP, invite-only vs self-registration, multi-org switcher scope in R1, and exact permission matrix / self-approval policy.

---

## 4. Test & Verification Status

- **Backend Lint & Type-Check:** `ruff check .` (0 issues), `ruff format --check .` (39 files formatted), `mypy app` (0 issues in 30 source files) — **Passing**.
- **Backend Tests (`pytest`):** **20 passed** (Phase 1 health/errors/logging: 9; Phase 2 models/constraints/tenant-FK/dev-seed: 5; Pydantic schema validation: 5; Alembic `0001`–`0002` upgrade/downgrade/parity on clean SQLite DB: 1) — **Passing**.
- **Frontend Lint, Format, Type-Check & Build:** `npm run format:check`, `npm run lint`, `npm run typecheck` (`tsc --noEmit`), and `npm run build` (`next build`) — **Passing (from Phase 1; unchanged in Phase 2)**.
- **Frontend Smoke Tests (`vitest`):** 3 passed (from Phase 1; unchanged in Phase 2) — **Passing**.
