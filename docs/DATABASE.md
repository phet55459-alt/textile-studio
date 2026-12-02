# Textile Studio — Database Design & Migration Guide

**Last Updated:** 2026-11-27  
**ORM / Migrations:** SQLAlchemy 2.x + Alembic (`apps/api/alembic`)  
**Target Engine:** PostgreSQL 16+ (with SQLite 3.45+ compatibility for isolated migration & unit tests)

---

## 1. Core Data & Isolation Principles

1. **Tenant Scoping at Both Application and Schema Layers:**
   Every organization-owned table stores a non-null `organization_id` (`organizations.id`, `ON DELETE CASCADE`) and indexes it. Parent-child relationships within a tenant (`projects -> jobs`, `jobs -> artwork_assets`, `jobs -> revisions`, `palettes -> palette_entries`, `separation_sets -> plates`, `revisions -> edit_operations / preflight_reports / exports / approvals`) use **composite foreign keys** `(organization_id, parent_id) -> parent(organization_id, id)` so cross-tenant linkage is blocked at the database constraint layer.
2. **No Binary Artwork in PostgreSQL:**
   `artwork_assets` stores only metadata (`original_filename`, `mime_type`, `file_size_bytes`, `width`, `height`, `colour_mode`, `has_alpha`, `embedded_dpi_x/y`, `checksum_sha256`, `is_immutable`) and an opaque private `storage_key` (`storage_backend`: `local` | `s3`). Public read schemas (`ArtworkAssetRead`, `ExportRead`) never expose `storage_key`.
3. **Immutable Source & Exported Revision Lineage:**
   - Original uploaded artwork (`asset_type = source_original`) is marked `is_immutable = true` and referenced by `revisions.source_asset_id` (`ON DELETE RESTRICT`).
   - `exports` links directly to `revision_id` with `ON DELETE RESTRICT` so revisions tied to exports cannot be silently deleted.
   - Approved revisions use `is_locked = true` and `status = approved`; subsequent edits must create a new child revision (`parent_revision_id`).
4. **Centralized Enums:**
   All statuses, roles, permissions, task types, edit operations, and audit actions live in `apps/api/app/core/enums.py` and persist lowercase string values enforced by database `CHECK` constraints (`native_enum=False`) for safe additive migrations.
5. **Acyclic Foreign Key Graph:**
   All 19 tables form a strict Directed Acyclic Graph (DAG). `jobs.source_asset_id` and `jobs.current_revision_id` are nullable UUID pointer columns rather than cyclic foreign keys, keeping table creation, cascades, and downgrades cycle-free.

---

## 2. Entity-Relationship Diagram (ERD)

```mermaid
erDiagram
    organizations ||--o{ organization_memberships : "has members"
    users ||--o{ organization_memberships : "joins"
    roles ||--o{ organization_memberships : "assigns"
    roles ||--o{ role_permissions : "grants"

    organizations ||--o{ projects : "owns"
    organizations ||--o{ audit_events : "records"
    users ||--o{ audit_events : "triggers"

    projects ||--o{ jobs : "contains"
    jobs ||--o{ artwork_assets : "stores metadata"
    jobs ||--o{ revisions : "tracks versions"
    jobs ||--o{ processing_runs : "runs async tasks"
    jobs ||--o{ palettes : "analyzes"

    revisions ||--o{ revisions : "forks (parent_revision_id)"
    artwork_assets ||--o{ revisions : "source_asset_id"
    revisions ||--o{ separation_sets : "produces"
    revisions ||--o{ edit_operations : "logs edits"
    revisions ||--o{ preflight_reports : "validates"
    revisions ||--o{ exports : "exports (RESTRICT)"
    revisions ||--o{ approvals : "reviews"

    palettes ||--o{ palette_entries : "contains"
    separation_sets ||--o{ plates : "contains"
    palette_entries ||--o{ plates : "maps colour"
    artwork_assets ||--o{ plates : "mask_asset_id"
    plates ||--o{ edit_operations : "targets"
```

---

## 3. Core Entity Catalogue

| Table | Model (`app/models/`) | Tenant Scope | Key Uniqueness & Constraints | Deletion Behavior |
|---|---|---|---|---|
| `users` | `User` (`identity.py`) | Global | Unique `email` | `CASCADE` memberships; `SET NULL` on creator/actor FKs |
| `organizations` | `Organization` (`identity.py`) | Root Tenant | Unique `slug`; `settings_json` defaults (`allow_self_approval=false`, `ai_training_opt_in=false`) | `CASCADE` deletes all org-owned child tables |
| `roles` | `Role` (`identity.py`) | System Catalog | Unique `key` (`OrgRole` enum) | `RESTRICT` while memberships reference the role |
| `role_permissions` | `RolePermission` (`identity.py`) | System Catalog | Unique `(role_id, permission)` | `CASCADE` when `Role` deleted |
| `organization_memberships` | `OrganizationMembership` (`identity.py`) | `organization_id` | Unique `(organization_id, user_id)`; index `(organization_id, status)` | `CASCADE` on org/user deletion; `RESTRICT` on role |
| `projects` | `Project` (`workspace.py`) | `organization_id` | Unique `(organization_id, id)`; index `(organization_id, status)` | `CASCADE` on org deletion |
| `jobs` | `Job` (`workspace.py`) | `organization_id` | Composite FK `(organization_id, project_id)`; unique `(organization_id, id)` | `CASCADE` from project/org |
| `artwork_assets` | `ArtworkAsset` (`workspace.py`) | `organization_id` | Composite FK `(organization_id, job_id)`; unique `(organization_id, storage_key)`; `file_size_bytes > 0`, `width/height > 0`, `length(checksum_sha256) = 64` | `CASCADE` from job unless `revisions.source_asset_id` restricts |
| `revisions` | `Revision` (`processing.py`) | `organization_id` | Composite FK `(organization_id, job_id)`; unique `(job_id, revision_number)`; `revision_number >= 1` | `CASCADE` from job unless `exports` restricts |
| `processing_runs` | `ProcessingRun` (`processing.py`) | `organization_id` | Composite FK `(organization_id, job_id)`; unique `(organization_id, task_type, idempotency_key)`; `progress_percent` `0..100`, `retry_count >= 0`; `source_asset_id` | `CASCADE` from job; `SET NULL` on `revision_id` / `source_asset_id` |
| `palettes` | `Palette` (`processing.py`) | `organization_id` | Composite FK `(organization_id, job_id)`; `name`, `algorithm_name`, `algorithm_version`, `settings_json`, `source_checksum_sha256`, `target_colour_count >= 1`, `total_pixels`/`analyzed_pixels`/`transparent_pixels`, `is_confirmed` | `CASCADE` from job; `SET NULL` on `source_asset_id`/`confirmed_by_id` |
| `palette_entries` | `PaletteEntry` (`processing.py`) | `organization_id` | Composite FK `(organization_id, palette_id)`; unique `(palette_id, entry_key)`; RGB `0..255`, `coverage_percent` `0..100` | `CASCADE` from palette |
| `separation_sets` | `SeparationSet` (`separation.py`) | `organization_id` | Composite FKs `(organization_id, job_id)` & `(organization_id, revision_id)`; `canvas_width > 0`, `canvas_height > 0` | `CASCADE` from job/revision |
| `plates` | `Plate` (`separation.py`) | `organization_id` | Composite FK `(organization_id, separation_set_id)`; `canvas_width > 0`, `canvas_height > 0`, RGB `0..255`; index `(separation_set_id, sort_order)` | `CASCADE` from separation set |
| `edit_operations` | `EditOperation` (`separation.py`) | `organization_id` | Composite FK `(organization_id, revision_id)`; unique `(revision_id, sequence_number)`; `sequence_number >= 1` | `CASCADE` from revision; `SET NULL` on `plate_id` |
| `preflight_reports` | `PreflightReport` (`quality.py`) | `organization_id` | Composite FKs `(organization_id, job_id)` & `(organization_id, revision_id)`; non-negative error/warning counts | `CASCADE` from job/revision |
| `exports` | `Export` (`quality.py`) | `organization_id` | Composite FKs `(organization_id, job_id)` (`CASCADE`) & `(organization_id, revision_id)` (`RESTRICT`) | `RESTRICT` prevents deleting exported revisions |
| `approvals` | `Approval` (`quality.py`) | `organization_id` | Composite FK `(organization_id, revision_id)`; index `(organization_id, decision)` | `CASCADE` from revision |
| `audit_events` | `AuditEvent` (`audit.py`) | `organization_id` | Append-only (no `updated_at`); indexes `(organization_id, created_at)` & `(organization_id, entity_type, entity_id)` | `CASCADE` on org deletion; `SET NULL` on `actor_user_id` |

---

## 4. Migrations & Seeding Workflow

### 4.1 Migration Revisions
1. `20261127_0001_initial_schema.py` — Creates all 19 tables, indexes, unique keys, check constraints, and composite tenant foreign keys.
2. `20261127_0002_seed_role_catalog.py` — Inserts the 5 system RBAC roles (`owner_admin`, `designer`, `prepress_operator`, `reviewer_approver`, `viewer`) and their baseline `role_permissions` using deterministic UUIDv5 IDs (fully reversible on `downgrade`).
3. `20261127_0003_auth_sessions_invitations_rls.py` — Adds `auth_sessions`, `organization_invitations`, and PostgreSQL Row-Level Security policies across organization-scoped tables.
4. `20261128_0004_projects_jobs_activity.py` — Adds `jobs.notes`, `jobs.assigned_to_id` (`users.id`, `ON DELETE SET NULL`), and project/job `AuditAction` enum check values (`project_created`, `project_updated`, `project_archived`, `project_restored`, `project_deleted`, `job_created`, `job_updated`, `job_status_changed`, `job_deleted`).
5. `20261128_0005_artwork_preview_and_status.py` — Adds `artwork_assets.preview_asset_id`, `preview_status` (`PreviewStatus`), `preview_error`, `is_active`, plus `source_preview` (`AssetType`) and `artwork_replaced` / `artwork_removed` / `artwork_preview_regenerated` (`AuditAction`) check values.
6. `20261128_0006_palette_metadata_and_analysis_audit.py` — Adds `processing_runs.source_asset_id`, `palettes.{name, source_asset_id, algorithm_name, algorithm_version, settings_json, source_checksum_sha256, ignore_transparent, analyzed_pixels, transparent_pixels, unique_colour_count, is_confirmed, confirmed_at, confirmed_by_id}`, and Phase 7 analysis/palette `AuditAction` enum check values.
7. `20261128_0007_artwork_embedded_metadata.py` — Adds `artwork_assets.embedded_metadata_json` (`JSONB`/`JSON`, defaulting `{}`) for sanitized EXIF/ICC/container metadata extracted safely during intake.

### 4.2 Running Migrations (from `apps/api`)
```powershell
# Apply all migrations using DATABASE_URL from .env
..\..\.venv\Scripts\alembic.exe upgrade head

# Create a new migration after editing ORM models
..\..\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_change"

# Roll back one revision
..\..\.venv\Scripts\alembic.exe downgrade -1
```

### 4.3 Development-Only Seed Commands
- `python -m app.db.seed` creates an idempotent demo organization (`textile-studio-demo`), 5 demo role accounts, and a baseline project/job/revision.
- `python -m app.db.seed_demo` adds explicitly `[Demo]`-labeled Phase 5 projects, jobs across workflow statuses, and activity entries (`--org-slug <slug>` optional).

- **Guardrail:** Both commands refuse execution unless `APP_ENV=development` (raise `PermissionError` / exit non-zero). Never run automatically on app startup or inside migrations.

```powershell
Push-Location apps/api
..\..\.venv\Scripts\python.exe -m app.db.seed
..\..\.venv\Scripts\python.exe -m app.db.seed_demo
Pop-Location
```

---

## 5. Deferred Tables (Not Created in MVP Phase 2)
Per `SRS §2.3` and `TAD §11.1`, `factory_profiles` (R2), repeat/tile configs (R2), and AI training consent/cleanup tables (R3) are intentionally deferred until customer validation and their respective phases.
