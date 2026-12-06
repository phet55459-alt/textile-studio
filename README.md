# Textile Studio

B2B textile artwork preparation and prepress workspace.

> **Current Stage:** Phase 1 — Project Foundation & Developer Environment  
> See [docs/BUILD_STATUS.md](docs/BUILD_STATUS.md) for active progress and [docs/REQUIREMENTS_TRACEABILITY.md](docs/REQUIREMENTS_TRACEABILITY.md) for feature coverage.

---

## Repository Layout

```text
textile-studio/
├── apps/
│   ├── api/                 # FastAPI modular monolith backend
│   └── web/                 # Next.js (App Router) + React + TypeScript + Tailwind CSS
├── infrastructure/docker/   # Optional local PostgreSQL + Redis compose setup
├── documents/               # Source specification documents (v1.0)
├── docs/                    # Living status, architecture decisions, open questions, traceability
├── .env.example             # Environment variable template (placeholders only)
└── README.md
```

---

## Prerequisites

- **Python:** `3.12+` (verified on `3.12.6`)
- **Node.js & npm:** `Node 22+` / `npm 10+` (verified on `v22.17.0` / `10.9.2`)
- **Git:** `2.47+`
- **Optional (for database check):** PostgreSQL `16+` (either native Windows/macOS/Linux Postgres or Docker Desktop)

---

## 1. Environment Setup

Copy the template environment file at the repository root:

```powershell
Copy-Item .env.example .env
```

Inspect `.env` and fill in local values as needed. Never commit `.env` or real secrets.

---

## 2. Backend Setup (`apps/api`)

Create a virtual environment at the repository root and install API dependencies (including lint, type-check, and test tools):

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -e "apps/api[dev]"
```

On macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e "apps/api[dev]"
```

### Run the Backend API

From `apps/api`:

```powershell
Push-Location apps/api
..\..\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify liveness:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/health
```

### Supabase Authentication & Database Setup

Textile Studio supports **Supabase** for PostgreSQL, Auth (`AUTH_PROVIDER=supabase`), and Storage:

1. Copy `.env.example` to `.env` and fill in:
   - `DATABASE_URL`: Supabase **Session Pooler** URI (port `5432`, `postgresql+psycopg://...?sslmode=require`).
   - `AUTH_PROVIDER=supabase` (or `AUTH_PROVIDER=local` for offline local testing without Supabase).
   - `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and optionally `SUPABASE_JWT_SECRET` (if your Supabase project uses HS256 JWTs instead of JWKS).
   - `AUTH_SECRET`: generate a random local secret (`python -c "import secrets; print(secrets.token_urlsafe(32))"`).
2. Run `alembic upgrade head` (migration `20261127_0003` creates `auth_sessions`, `organization_invitations`, and enables PostgreSQL RLS on all `public` tables).

### Database Migrations & Development Seed

Once `DATABASE_URL` is configured in `.env`, apply Alembic migrations from `apps/api`:

```powershell
Push-Location apps/api
..\..\.venv\Scripts\alembic.exe upgrade head
Pop-Location
```

Optional development-only sample data (creates a demo organization, 5 role accounts, and a draft project/job; refuses to run unless `APP_ENV=development`):

```powershell
Push-Location apps/api
..\..\.venv\Scripts\python.exe -m app.db.seed
Pop-Location
```

Optional separate demo seed for explicitly `[Demo]`-labeled Phase 5 sample projects, jobs, and activity timeline entries (`APP_ENV=development` only):

```powershell
Push-Location apps/api
..\..\.venv\Scripts\python.exe -m app.db.seed_demo
Pop-Location
```

See [docs/DATABASE.md](docs/DATABASE.md) for the entity-relationship diagram, tenant isolation constraints, and migration commands.

### Development-Only Database Connection Check

If PostgreSQL is running (for example via `docker compose -f infrastructure/docker/docker-compose.yml up -d postgres` and configuring `DATABASE_URL` in `.env`):

- **CLI check** (from `apps/api`):
  ```powershell
  ..\..\.venv\Scripts\python.exe -m app.db.check
  ```
- **HTTP check** (enabled only when `APP_ENV=development`):
  ```powershell
  Invoke-RestMethod http://127.0.0.1:8000/api/v1/health/db
  ```

---

## 3. Frontend Setup (`apps/web`)

Install Node dependencies:

```powershell
Push-Location apps/web
npm install
Pop-Location
```

### Run the Frontend Dev Server

```powershell
Push-Location apps/web
npm run dev
```

Open `http://localhost:3000` in your browser. The Overview page queries `NEXT_PUBLIC_API_BASE_URL` (default `http://localhost:8000/api/v1/health`) and displays backend connectivity status.

---

## 4. Verification Commands (Lint, Format, Type-Check, Tests)

### Backend (`apps/api`)

```powershell
Push-Location apps/api
..\..\.venv\Scripts\ruff.exe check .
..\..\.venv\Scripts\ruff.exe format --check .
..\..\.venv\Scripts\mypy.exe app
..\..\.venv\Scripts\pytest.exe
Pop-Location
```

Auto-format Python code with:

```powershell
.venv\Scripts\ruff.exe format apps/api
```

### Frontend (`apps/web`)

```powershell
Push-Location apps/web
npm run lint
npm run format:check
npm run typecheck
npm run test
npm run build
Pop-Location
```

Auto-format frontend code with:

```powershell
Push-Location apps/web; npm run format; Pop-Location
```

---

## 5. Troubleshooting

- **Backend unreachable in browser (`NETWORK_ERROR`):**
  1. Ensure Uvicorn is running on `http://127.0.0.1:8000`.
  2. Confirm `CORS_ORIGINS` in `.env` includes `http://localhost:3000` (and `http://127.0.0.1:3000` if opened via loopback IP).
  3. Confirm `NEXT_PUBLIC_API_BASE_URL` matches the backend host and port.
- **Database check returns `DATABASE_UNAVAILABLE` (`not_configured` or `unreachable`):**
  1. Verify `DATABASE_URL` in `.env` uses the SQLAlchemy + psycopg format: `postgresql+psycopg://<user>:<password>@localhost:5432/<db>`.
  2. Verify PostgreSQL is running and accepting connections on port `5432`.
  3. Outside `APP_ENV=development`, `/api/v1/health/db` intentionally returns `404`.
- **Windows PowerShell script execution error:**
  - If activating `.venv\Scripts\Activate.ps1` is blocked, invoke tools directly via `.venv\Scripts\python.exe`, `.venv\Scripts\pytest.exe`, etc. (as shown above).
- **OneDrive sync locks / slow `node_modules`:**
  - Exclude `.venv/`, `apps/web/node_modules/`, and `apps/web/.next/` from OneDrive syncing or pause sync during large installs if file-lock errors occur.

---

## 6. QA & Production Deployment Documentation

- **Release QA Report:** See [`docs/QA_REPORT.md`](docs/QA_REPORT.md) for benchmark results, memory sizing (`>= 2 GB RAM` per concurrent worker slot), accessibility/responsive audit, and open verification items.
- **Deployment & Operations Runbook:** See [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) for externalized env contracts, fail-fast startup checks (`python -m app.core.deployment --check`), readiness probes (`GET /api/v1/health/ready`), Alembic migration & RLS checks, backup/restore parity drills (`python apps/api/scripts/verify_backup_restore.py --local-drill`), temporary storage cleanup (`python -m app.services.storage.cleanup`), rollback steps, and optional vendor-neutral templates in [`infrastructure/docker/`](infrastructure/docker/).
