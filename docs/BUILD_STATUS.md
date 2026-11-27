# Textile Studio — Build Status

**Last Updated:** 2026-11-27  
**Current Phase:** Phase 1 — Project Foundation and Developer Environment (Completed; ready for Phase 2)  
**Overall Project State:** Runnable FastAPI + Next.js foundation with strict typing, lint/format, redacting logger, structured error envelope, dev DB check, and passing smoke tests.

---

## 1. Repository & Environment Audit

### 1.1 Workspace Contents Observed
- `documents/` — All 7 v1.0 specification documents (unchanged).
- `docs/` — Phase tracking, architecture decisions, open questions, and traceability matrix.
- `apps/api/` — FastAPI foundation (`app/main.py`, `app/core/config.py`, `app/core/logging.py`, `app/core/errors.py`, `app/db/session.py`, `app/db/check.py`, `app/api/routes/health.py`, `tests/`).
- `apps/web/` — Next.js 15 + React 19 + TypeScript (strict) + Tailwind CSS foundation (`app/`, `components/health-status-card.tsx`, `lib/env.ts`, `services/api-client.ts`, `types/api.ts`, `tests/`).
- `infrastructure/docker/docker-compose.yml` — Optional PostgreSQL 16 + Redis 7 services for local dev.
- `.env.example`, `.gitignore`, `README.md`.

### 1.2 Remaining Infrastructure Deferred to Later Phases
- Alembic migrations & ORM models (Phase 2 when User/Org/Membership entities are introduced).
- `apps/workers/` and `engines/` modules (Phases 3–7 per roadmap).
- Private storage adapters (`local` / `s3`) implementation (Phase 3 artwork intake).
- Active local PostgreSQL / Redis instance (optional in Phase 1; required for Phase 2 migrations/runtime).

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
| **1** | Foundation & Infrastructure (`TS-010`) | Git init, monorepo layout, `.env.example`, `README.md`, FastAPI foundation (`/api/v1/health`, dev DB check, structured errors, secret-redacting logging), Next.js + TS strict + Tailwind shell, lint/typecheck/smoke tests | Phase 0 sign-off | **Complete** |
| **2** | Auth, Multi-Tenancy, RBAC & Audit (`TS-011`–`TS-013`, `TS-090`, `TS-092`) | Alembic + PostgreSQL schema, session/auth, user profile & org membership, org switcher, 5-role backend RBAC, immutable audit log, cross-tenant isolation tests | Phase 1; resolve `OQ-AUTH-01..03`, local Postgres (`OQ-ENV-01`) | Pending |
| **3** | Projects, Jobs & Artwork Intake (`TS-014`, `TS-020`–`TS-023`, `TS-091`) | Dashboard, project/job CRUD & reopening, PNG/JPEG magic-byte upload validation, SHA-256 checksum, immutable source storage, metadata extraction | Phase 2 | Pending |
| **4** | Async Pipeline, Colour Analysis & Palettes (`TS-030`–`TS-035`, `TS-100`, `TS-101`) | `ProcessingRun` async lifecycle, exact colour extraction, explicit palette quantization/reduction, locked colours, coverage stats, palette review/merge/rename | Phase 3; resolve `ADR-008` | Pending |
| **5** | Separation Generation & Previews (`TS-040`–`TS-043`) | Aligned per-colour mask/plate generation, shared canvas invariants, composite preview reconstruction, isolated plate preview, 3-column workspace shell | Phase 4 | Pending |
| **6** | Separation Editor & Undo/Redo (`TS-050`–`TS-057`) | Canvas zoom/pan/fit/pixel inspector/checkerboard, brush, eraser, fill, connected-region select, merge/split plates, recolour/reassign, rename/swatch edit, server operation stack + undo/redo | Phase 5; resolve `ADR-009`, `OQ-TECH-06` | Pending |
| **7** | Preflight, Revisions & Export (`TS-060`–`TS-062`, `TS-070`–`TS-074`, `TS-080`–`TS-081`) | Structural preflight checks & export gate, save/reopen revisions & history, PNG + configurable TIFF + composite + JSON/CSV manifests + ZIP bundle, authorized expiring downloads | Phase 6; confirm export parameters (`OQ-PROD-04`) | Pending |
| **8** | Pilot Hardening, Benchmarks & Security Gate (`TS-102`–`TS-104`) | Playwright E2E suite, cross-tenant & upload security tests, large-image memory/runtime benchmarks, reference accuracy comparison, operational readiness gate | Phase 7 + customer fixtures | Pending |
| **9** | Production Workflow Expansion — R2 (`TS-082`–`TS-084`, `TS-093`, `TS-110`–`TS-114`) | Team review/approval UI, revision diff, member management UI, TIFF/PSD intake, factory profiles, validated spot channels, repeat inspection/tiling, batch jobs, validated PSD export | Phase 8 pilot acceptance + R2 customer confirmation | Deferred (R2) |
| **10** | Advanced Textile Platform — R3 (`TS-094`, `TS-120`–`TS-124`) | Colourways & palette libraries, Lab/Delta-E colour management, motif/vectorization, opt-in AI cleanup suggestions, automation/integrations | Phase 9 + explicit customer scope | Deferred (R3) |

---

## 3. Active Blockers Before Phase 2

1. **PostgreSQL Runtime (`OQ-ENV-01`):** `docker` and `psql` are not installed on this machine (`python -m app.db.check` reports `not_configured` until `DATABASE_URL` points to a running Postgres instance). Required before Phase 2 Alembic migrations and DB integration tests.
2. **Auth & Tenancy Decisions (`OQ-AUTH-01..03`):** Confirm password/cookie+CSRF vs external IdP, invite-only vs self-registration, multi-org switcher scope in R1, and exact permission matrix / self-approval policy.

---

## 4. Test & Verification Status

- **Backend Lint & Type-Check:** `ruff check .` (0 issues), `ruff format --check .` (15 files formatted), `mypy app` (0 issues in 12 files) — **Passing**.
- **Backend Tests (`pytest`):** 9 passed (health endpoint, request ID propagation, dev-only DB health gating & DSN secret masking, structured 404/422/500 envelopes, log secret/artwork redaction) — **Passing**.
- **Frontend Lint, Format, Type-Check & Build:** `npm run format:check`, `npm run lint`, `npm run typecheck` (`tsc --noEmit`), and `npm run build` (`next build`) — **Passing**.
- **Frontend Smoke Tests (`vitest`):** 3 passed (`HomePage` + `HealthStatusCard` connected & error states, `ApiClientError` structured error parsing) — **Passing**.
- **Live Startup Verification:** Started `uvicorn` (`127.0.0.1:8000`) and `next start` (`127.0.0.1:3000`); verified `GET /api/v1/health` returned `ok` and `GET /` & `GET /dashboard` returned HTTP `200` — **Passing**.
