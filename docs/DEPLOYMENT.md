# Textile Studio — Production & Staging Deployment Runbook

**Phase Covered:** Phase 15 — Deployment, Configuration, and Production Readiness (`TAD §§14–21`, `Security §§6–11`, [`docs/QA_REPORT.md`](QA_REPORT.md))  
**Hosting Neutrality (`OQ-SEC-07`, `OQ-TECH-04`):** This runbook intentionally avoids assuming an unchosen cloud vendor. Use managed PostgreSQL + Supabase Storage (`STORAGE_BACKEND=s3`) with either a systemd/VM host, any container orchestrator using the optional templates in [`infrastructure/docker/`](../infrastructure/docker/), or an enterprise PaaS.  
**Operational Guardrail:** Never store real secrets in Git, container images, or `NEXT_PUBLIC_*` frontend variables. Never run `DROP`, `TRUNCATE`, or unbacked schema downgrades against production data.

---

## 1. Environment & Secret Configuration Contract

All supported runtime keys and defaults are documented in [`.env.example`](../.env.example). Inject environment variables strictly via your secret manager or orchestrator at process startup.

### 1.1 Environment Boundary (`TAD §20`, `Security §8`)
- **Backend (`apps/api`) — Private Runtime Only:** Holds `DATABASE_URL`, `AUTH_SECRET`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWT_SECRET`, `OBJECT_STORAGE_ACCESS_KEY`, `OBJECT_STORAGE_SECRET_KEY`, `REDIS_URL`, and `ERROR_MONITORING_WEBHOOK_URL`.
- **Frontend (`apps/web`) — Public Browser Bundle Only:** Reads **only** `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_APP_ENV` ([`apps/web/lib/env.ts`](../apps/web/lib/env.ts)). Build-time `--build-arg` values are baked into client JS bundles—**never** pass server credentials there.
- **Repository Hygiene (`.gitignore` / `.dockerignore`):** `.env`, `.env.local`, `.env.*.local`, `*.pem`, `*.key`, `storage/`, `apps/api/storage/`, `tmp/`, and `.next*` are excluded from Git and Docker build contexts.

### 1.2 Startup Fail-Fast Validation (`app/core/deployment.py`)
FastAPI executes `assert_deployment_settings_valid(settings)` inside its `lifespan` startup hook ([`apps/api/app/main.py`](../apps/api/app/main.py)). When `APP_ENV` is `staging` or `production`, boot is blocked if any of the following fail:
1. `AUTH_SECRET` is empty, equals the dev placeholder (`dev-insecure-change-me-in-production`), or is shorter than 32 characters.
2. `DATABASE_URL` is missing or points to `sqlite` in `staging` or `production`.
3. `AUTH_PROVIDER=local` is active in `production` (set `supabase` or approved SSO per `OQ-AUTH-01`).
4. `COOKIE_SECURE=false` in `production` or `COOKIE_SAMESITE=none` without `COOKIE_SECURE=true`.
5. `CORS_ORIGINS` contains wildcard `*`.
6. `STORAGE_BACKEND=s3` is missing `SUPABASE_URL` / `OBJECT_STORAGE_ENDPOINT`, `OBJECT_STORAGE_BUCKET`, or `SUPABASE_SERVICE_ROLE_KEY` / (`OBJECT_STORAGE_ACCESS_KEY` + `OBJECT_STORAGE_SECRET_KEY`).

Pre-flight CLI verification (run inside CI or prior to process restart):
```bash
cd apps/api
python -m app.core.deployment --check
```

---

## 2. Production Frontend Build (`apps/web`)

[`apps/web/next.config.ts`](../apps/web/next.config.ts) disables `X-Powered-By`, enforces `reactStrictMode: true`, isolates dev (`distDir: ".next-dev"`) from production (`distDir: ".next"`), and emits baseline security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`).

### Build & Run (Host / PaaS)
```bash
cd apps/web
NEXT_PUBLIC_API_BASE_URL=https://api.your-domain.example \
NEXT_PUBLIC_APP_ENV=production \
npm ci && npm run build

# Start production Next.js server behind your TLS reverse proxy:
PORT=3000 HOSTNAME=0.0.0.0 npm run start
```

### Optional Container Build (`OQ-SEC-07` Vendor-Neutral)
```bash
docker build -f infrastructure/docker/Dockerfile.web \
  --build-arg NEXT_PUBLIC_API_BASE_URL=https://api.your-domain.example \
  --build-arg NEXT_PUBLIC_APP_ENV=production \
  -t textile-studio-web:release .
```

---

## 3. Production Backend Server Configuration (`apps/api`)

### 3.1 Worker & Memory Sizing (`docs/QA_REPORT.md §3.2`)
Benchmarks on deterministic `4096x4096` (`16.78 MP`) separations measured `~592 MB` Python/NumPy heap for analysis and `~608 MB` Python/NumPy heap for 8-plate separation plus `~200–350 MB` `libvips`/native process overhead.
- **Minimum Memory Allocation:** Provision at least **2 GB RAM per concurrent worker slot** (for example, `UVICORN_WORKERS=2` -> minimum `4 GB` API/worker container RAM) unless `MAX_IMAGE_PIXELS` is lowered below `100_000_000`.
- **Reverse Proxy & Host Validation:** Configure `TRUSTED_HOSTS=api.your-domain.example` (`TrustedHostMiddleware` activates automatically whenever `"*"` is removed) and `FORWARDED_ALLOW_IPS=<proxy-ip-or-cidr>`.

### 3.2 Run Command (Host / PaaS)
```bash
export PYTHONPATH="$(pwd)/apps/api:$(pwd)"
cd apps/api
python -m app.core.deployment --check
uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --workers "${UVICORN_WORKERS:-2}" \
  --proxy-headers \
  --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}"
```

Optional vendor-neutral container template: [`infrastructure/docker/Dockerfile.api`](../infrastructure/docker/Dockerfile.api).

---

## 4. Database Migration & Supabase PostgreSQL Procedure

Current Alembic head: **`20261203_0012_psd_layered_export_format`** (12 revisions `0001`–`0012` in [`apps/api/alembic/versions/`](../apps/api/alembic/versions/)).

### 4.1 Critical Supabase Connection Rule
- **Migrations / DDL:** Connect Alembic using the direct PostgreSQL connection or Supabase **Session Pooler (`:5432`)**, **not** Transaction Pooler (`:6543`), because DDL advisory locks and multi-statement migration transactions fail or misbehave under transaction pooling.
- **RLS Enforcement:** Revision `20261127_0003_auth_sessions_invitations_rls.py` executes `ALTER TABLE ... ENABLE ROW LEVEL SECURITY` on PostgreSQL tables in `public` so Supabase PostgREST cannot expose tenant rows directly via `anon`/`authenticated` roles.

### 4.2 Ordered Migration Steps
1. Take a pre-migration database snapshot (see Section 9).
2. Inspect current database revision:
   ```bash
   cd apps/api
   alembic current
   ```
3. Run forward migrations (never auto-run DDL inside web request handlers):
   ```bash
   alembic upgrade head
   ```
4. Verify PostgreSQL RLS state on `public` tables:
   ```sql
   SELECT tablename, rowsecurity
   FROM pg_tables
   WHERE schemaname = 'public'
   ORDER BY tablename;
   ```
   Every application table (excluding `alembic_version`) must report `rowsecurity = true`.

---

## 5. Private Object Storage Configuration

Artwork uploads, separation plates, revisions, and ZIP export bundles contain confidential commercial designs (`Security §7`).

1. Set `STORAGE_BACKEND=s3` in staging/production (`LOCAL_STORAGE_PATH` is only permitted cleanly in single-node development/CI or explicit ephemeral smoke environments).
2. Provision a **private** bucket (e.g., `OBJECT_STORAGE_BUCKET=textile-studio-private`) with **Public access disabled**.
3. Ensure bucket RLS denies `anon` and direct browser `authenticated` reads/writes; all object writes and downloads flow through backend API authorization using `SUPABASE_SERVICE_ROLE_KEY` (or scoped `OBJECT_STORAGE_ACCESS_KEY` / `OBJECT_STORAGE_SECRET_KEY`).
4. Exports are never served from permanent unsigned URLs. `GET /api/v1/exports/{export_id}/download` enforces HMAC signatures, expiry (`EXPORT_DOWNLOAD_TTL_SECONDS=300`), active tenant membership, and RBAC permission checks, emitting `EXPORT_DOWNLOADED` or `PERMISSION_DENIED` audit records.

---

## 6. Background Worker & Task Recovery Topology

- **Current Execution Path ([`apps/api/app/services/tasks/dispatcher.py`](../apps/api/app/services/tasks/dispatcher.py)):** Async analysis, separation, and export jobs dispatch via FastAPI `BackgroundTasks` behind `TaskDispatcher` (preserving the [`ADR-008`](../docs/DECISIONS.md) boundary so external queue workers can swap in without changing API/frontend contracts).
- **Important Scaling Tradeoff (`OQ-TECH-04`):** Because `BackgroundTasks` runs in-process inside the Uvicorn worker serving the HTTP request, keep `UVICORN_WORKERS` bounded by `>= 2 GB RAM / slot` and avoid multi-minute proxy timeouts (`>= 600s` backend timeout for synchronous preview fallback paths). When separating API nodes from heavy CPU worker nodes or running autoscaling pods, introduce an external Redis broker (`REDIS_URL`) + Dramatiq/Celery worker pool using [`infrastructure/docker/docker-compose.yml`](../infrastructure/docker/docker-compose.yml) as the local Redis reference.
- **Orphaned Task Recovery ([`apps/api/app/services/tasks/reconciliation.py`](../apps/api/app/services/tasks/reconciliation.py)):** If a worker process crashes mid-job, any `ProcessingRun` or `Export` stuck in `queued`/`running` past `STALE_TASK_TIMEOUT_SECONDS=1800` is automatically reconciled to `failed` (`TASK_TIMEOUT`) on status/retry reads, audited as `SYSTEM`/`FAILURE`, and unblocked for user retry.

---

## 7. Health & Readiness Probes

| Endpoint | Purpose | Expected Responses | Auth / Env Rules |
|---|---|---|---|
| `GET /api/v1/health` | Process liveness | `200 OK` (`status`, `service`, `version`, `environment`, `timestamp`) | Always public; no secrets |
| `GET /api/v1/health/ready` | Load-balancer / orchestrator readiness (`checks.database` + `checks.storage`) | `200 OK` (`status: "ready"`) or `503 SERVICE_NOT_READY` | Fails closed without exposing DSNs, bucket keys, or disk paths |
| `GET /api/v1/health/db` | Diagnostic DB check | `200 OK` or `404` | Enabled **only** when `APP_ENV=development` |

Configure orchestrator/load-balancer readiness probes against `GET /api/v1/health/ready` (`interval >= 15s`, `timeout >= 5s`) and liveness probes against `GET /api/v1/health`.

---

## 8. Structured Logging & Error Monitoring Hooks

- **JSON Structured Logging ([`apps/api/app/core/logging.py`](../apps/api/app/core/logging.py)):** Set `LOG_FORMAT=json` and `LOG_LEVEL=INFO` in staging/production. Every HTTP request carries `X-Request-ID` in response headers and structured logs.
- **Secret Redaction:** `RedactionFilter` and `redact_text` automatically scrub embedded DSN passwords, `Bearer` headers, key/value secrets (`password`, `secret`, `token`, `signature`, `api_key`, `access_key`, `secret_key`, `database_url`, `signed_url`), `exc_text`, and URL signature/token query parameters before writing stdout logs.
- **Sanitized Error Monitoring Hook ([`apps/api/app/core/monitoring.py`](../apps/api/app/core/monitoring.py)):** Unhandled exceptions (`500 INTERNAL_ERROR` via `handle_unexpected_error`) emit a `SanitizedErrorEvent` (`service`, `environment`, `request_id`, `method`, `route`, `exception_type`, `message`, `timestamp`) where `message` is scrubbed of secrets and local filesystem paths (`[PATH]`). Set `ERROR_MONITORING_WEBHOOK_URL` (`ERROR_MONITORING_TIMEOUT_SECONDS=2.0`) to forward sanitized `5xx` telemetry to your alerting webhook or APM bridge without sending raw tracebacks or customer pixels.

---

## 9. Backup & Restore Verification Procedure

Back up PostgreSQL **and** Private Object Storage in paired snapshots so DB metadata keys (`ArtworkAsset.storage_key`, `Revision.snapshot_storage_key`, `Export.storage_key`, `checksum_sha256`) stay consistent with stored blobs.

### 9.1 Backup Procedure
1. **PostgreSQL:** Run logical dump via Session Pooler / primary (`:5432`) in custom archive format (plus managed provider PITR snapshots):
   ```bash
   pg_dump --format=custom --no-owner --no-acl --file="textile_studio_$(date -u +%Y%m%dT%H%M%SZ).dump" "$DATABASE_URL_PG"
   ```
2. **Private Object Storage:** Replicate/snapshot the private bucket prefix (`orgs/`) to an encrypted immutable backup bucket/region with versioning enabled and public access blocked.

### 9.2 Restore Procedure (Clean Target Environment)
1. Provision fresh PostgreSQL database and empty private target bucket.
2. Restore PostgreSQL dump:
   ```bash
   pg_restore --clean --if-exists --no-owner --no-acl --dbname="$TARGET_DATABASE_URL_PG" textile_studio_<timestamp>.dump
   ```
3. Run `alembic current` (and `alembic upgrade head` if moving forward) and verify RLS (`Section 4.2`).
4. Sync object storage backup prefix into the target bucket before starting traffic.
5. Run read-only checksum integrity check against the restored database + storage backend:
   ```bash
   cd apps/api
   python scripts/verify_backup_restore.py --verify-live-checksums
   ```

### 9.3 Automated Non-Destructive Drill (Executable Anywhere / CI)
Verify end-to-end Alembic schema parity (`0001..head`) + SQLite/LocalStorage backup/restore + SHA-256 checksum matching inside an isolated temp directory without touching production DB or storage:
```bash
python apps/api/scripts/verify_backup_restore.py --local-drill
```

---

## 10. File Retention & Temporary Staging Cleanup

- **Protected Assets:** Never auto-delete `ArtworkAsset`, `Revision`, `Export` history, or `AuditLog` entries without explicit approved customer retention policy (`OQ-SEC-03` remains open/pending pilot sign-off).
- **Temporary Staging Artifacts (`app/services/storage/cleanup.py`):** Multipart upload staging (`upload_`), background staging copies (`derived_`, `fetch_`), and readiness probe artifacts (`ready_`) inside `.tmp/` can safely expire after `TEMP_FILE_MAX_AGE_HOURS=24`.
- **Dry-Run Inspection (default, read-only):**
  ```bash
  cd apps/api
  python -m app.services.storage.cleanup
  ```
- **Apply Cleanup (cron / scheduled maintenance job):**
  ```bash
  cd apps/api
  python -m app.services.storage.cleanup --apply
  ```
  `cleanup.py` only inspects `.tmp/` files matching staging prefixes older than the cutoff and reports `protected_db_assets_count` without mutating any immutable `orgs/` object key.

---

## 11. HTTPS, Reverse Proxy, CORS & Cookie Hardening

Set behind a TLS-terminating reverse proxy (`HTTPS` mandatory on external ingress):
- **Cookies & CSRF:** `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`. Access/refresh cookies remain `HttpOnly`; CSRF header (`X-CSRF-Token`) stays active for cookie-authenticated mutations.
- **CORS:** Set `CORS_ORIGINS=https://studio.your-domain.example` (exact scheme + host, never `*`).
- **Host Header Protection:** Set `TRUSTED_HOSTS=api.your-domain.example` so spoofed `Host` headers receive `400 Invalid host header`.
- **Proxy Forwarding:** Pass `X-Forwarded-For` and `X-Forwarded-Proto: https` from the reverse proxy, and restrict Uvicorn `--forwarded-allow-ips` to the reverse proxy IP/CIDR (`FORWARDED_ALLOW_IPS`).
- **Edge Security Headers:** At the reverse proxy/CDN edge, add `Strict-Transport-Security: max-age=31536000; includeSubDomains` and a verified `Content-Security-Policy` aligned with your deployed API/origin domains.

---

## 12. Release Checklist & Rollback Procedure

### 12.1 Pre-Deploy Go/No-Go Checklist
- [ ] All backend (`ruff`, `mypy`, `pytest`) and frontend (`tsc`, `next lint`, `vitest`, `next build`) checks pass on release commit.
- [ ] `.env` secrets verified in target secret manager; `python -m app.core.deployment --check` exits `0`.
- [ ] Pre-migration `pg_dump` + object storage snapshot completed.
- [ ] `alembic upgrade head` succeeded on target PostgreSQL (`:5432` session connection) and RLS check passed.
- [ ] API `GET /api/v1/health/ready` returns `200 {"status": "ready"}`.
- [ ] No unresolved `AUTH_PROVIDER=local` or `CORS_ORIGINS=*` in production env.

### 12.2 Ordered Rollback Procedure
1. **Application Regression (No Breaking Schema Change):**
   - Re-deploy previous known-good API and Web artifact tags/builds and verify `GET /api/v1/health/ready` returns `200`.
2. **Schema-Coupled Rollback (Executed Only After Stopping New App Traffic):**
   - Put frontend/API in maintenance mode (`0` active writers).
   - Take a diagnostic backup of current DB state before reverting.
   - Either run targeted `alembic downgrade <prior_revision>` (only if the prior release does not require preserved new columns/data) **or** restore the pre-migration `pg_dump` cleanly into PostgreSQL (`Section 9.2`).
   - Re-deploy previous API and Web versions, verify RLS (`Section 4.2`), run `verify_backup_restore.py --verify-live-checksums`, and execute the staging smoke checklist.

---

## 13. Staging Smoke-Test Checklist

Execute after every staging deployment before promoting to production:
1. **Health & Readiness:** `GET /api/v1/health` -> `200`; `GET /api/v1/health/ready` -> `200` (`status: "ready"`, `database: "connected"`, `storage: "ready"`); `GET /api/v1/health/db` -> `404` outside development.
2. **Authentication & Session Security:** Sign in (`POST /api/v1/auth/login` or Supabase SSO), verify `Secure; HttpOnly` cookies, verify CSRF enforcement on state changes, verify `GET /api/v1/auth/me`, test token refresh and workspace switch.
3. **Projects & Jobs:** Create project + job (`POST /api/v1/projects`, `POST /api/v1/jobs`), verify list/pagination and activity trail.
4. **Private Upload & Preview:** Upload representative PNG/JPEG artwork (`<= 50 MB`), verify preview image renders via authenticated endpoint without leaking `storage_key`.
5. **Colour Analysis & Palette Confirm:** Run analysis (`exact` or `quantized`), verify completion/poll, edit/lock swatch metadata, confirm palette.
6. **Separation Plates & Non-Destructive Edit:** Generate separations (`queued -> running -> succeeded`), open plate editor, apply brush/erase stroke, save revision, verify revision timeline & non-destructive restore.
7. **Preflight & Export Download:** Run preflight (`GET /api/v1/jobs/{id}/preflight`), queue ZIP export (`POST /api/v1/jobs/{id}/exports`), download via signed URL (`GET /api/v1/exports/{id}/download`), verify tampered signature returns `401`/`403` and disabled `tiff_zip` returns `400`.
8. **Tenant Isolation & Secret-Free Observability:** Attempt cross-organization read (`403`/`404` denial + `PERMISSION_DENIED` audit log), trigger validation error, and inspect structured logs to confirm `0` secrets, tokens, or DSN credentials appear.

---

## 14. Operational Risks & Unresolved Production Settings

Do **not** launch unattended customer production traffic until these remaining items from [`docs/OPEN_QUESTIONS.md`](OPEN_QUESTIONS.md) and [`docs/QA_REPORT.md`](QA_REPORT.md) are formally closed:
- **`OQ-SEC-07` / `OQ-TECH-04`:** Select target cloud hosting platform and decide whether async processing stays on `BackgroundTasks` (single-instance bounded workers) or scales out to Redis + Dramatiq/Celery workers.
- **`CONF-05` / `OQ-PROD-04..06` / `OQ-SEC-02`:** Finalize multi-page TIFF compression/bit-depth/endianness, press polarity, and `PREFLIGHT_TARGET_DPI` (`ENABLE_TIFF_EXPORT=false` and `PREFLIGHT_TARGET_DPI=None` stay safely gated until confirmed).
- **`TS-002` / `TS-103` / `OQ-PROD-14`:** Supply 5–10 real factory customer artworks + manually approved reference plates under NDA to validate separation accuracy outside synthetic fixtures.
- **`OQ-SEC-01`, `OQ-SEC-03..06`, `OQ-SEC-08`:** Finalize Supabase Postgres/Storage tier encryption/key rotation, customer artwork retention/purge SLA, IP allowlist policy (if any), and contractual non-training guarantee (`OQ-SEC-08`).
- **`TS-104`:** Add Playwright browser E2E suite against deployed staging UI once staging URL and test tenant accounts are provisioned.
