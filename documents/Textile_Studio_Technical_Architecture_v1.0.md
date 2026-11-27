# TEXTILE STUDIO

## Technical Architecture Document (TAD)

**Document version:** 1.0\
**Status:** Proposed technical architecture\
**Related document:** Textile Studio PRD v1.0\
**Source blueprint:** Textile Studio Master Product Requirements &
Technical Project Blueprint, Version 1.0, 25 November 2026\
**Product type:** B2B SaaS -- Industrial Textile Artwork Preparation\
**Architecture approach:** Modular monolith with asynchronous
image-processing workers

------------------------------------------------------------------------

## 1. Purpose

This document describes the proposed software architecture for Textile
Studio. It translates the product requirements into a technical design
covering:

-   Application structure and system boundaries.
-   Frontend, backend and processing components.
-   Image-processing pipeline.
-   Data storage and database entities.
-   API boundaries and background-job orchestration.
-   Separation editor architecture.
-   Export and preflight architecture.
-   Security, reliability, testing and deployment.
-   Implementation sequence and unresolved technical decisions.

This is a proposed architecture for the first MVP and its planned
evolution. It is not a confirmed factory or machine specification.

## 2. Architecture Goals

The architecture must:

1.  Support a browser-based artwork preparation workspace.
2.  Preserve the original uploaded artwork as an immutable source.
3.  Generate colour masks and plates with identical canvas dimensions
    and pixel alignment.
4.  Keep deterministic image processing separate from AI inference.
5.  Support manual operator correction and revision history.
6.  Run expensive image processing outside the web request lifecycle.
7.  Record the algorithm version and settings used for each generated
    revision.
8.  Export portable files and a manifest.
9.  Support organization-level data isolation.
10. Allow validated production profiles and format-specific exporters to
    be added later without redesigning the core.

### Non-goals for the initial architecture

-   A large microservices system.
-   AI as the authority for pixel-level production output.
-   Generic machine-ready positive/negative generation before process
    validation.
-   Unvalidated trapping, underbase, halftone or registration defaults.
-   Full enterprise or on-premises deployment before a customer requires
    it.

## 3. Core Architecture Principles

### 3.1 Modular monolith first

Build one main backend application with clear internal modules. Run
image processing in separate worker processes. This gives the project
separation of responsibilities without introducing premature
distributed-system complexity.

### 3.2 Deterministic core

Exact colour extraction, mask generation, image manipulation and file
encoding should use conventional image-processing operations. AI
features may later suggest regions or cleanup actions, but
production-critical changes must remain reviewable by an operator.

### 3.3 Immutable source assets

Never overwrite the original uploaded file. Generated plates, previews,
edits and exports must be stored as derived assets linked to a project
revision.

### 3.4 Reproducible processing

Every processing run should record: - Source asset checksum. -
Processing algorithm and version. - User-selected options. - Palette and
separation settings. - Output dimensions. - Creation time and initiating
user. - Processing result and error details.

### 3.5 Production configuration must be explicit

Machine profiles, screen order, polarity, DPI, trapping, underbase and
repeat settings must be configurable only after they are confirmed for
the relevant customer workflow.

### 3.6 Portable output

Users must be able to export their work in documented file formats and
use it outside Textile Studio.

------------------------------------------------------------------------

## 4. System Context

### 4.1 External actors

  -----------------------------------------------------------------------
  Actor                               Interaction
  ----------------------------------- -----------------------------------
  Textile Designer                    Uploads artwork, reviews palette,
                                      edits separations and saves
                                      revisions

  Prepress Operator                   Inspects plates, corrects regions,
                                      runs preflight and exports

  Production Manager                  Reviews proofs, compares revisions
                                      and approves or rejects

  Workspace Admin                     Manages users, roles, projects and
                                      settings

  Downstream production software      Receives exported plate files or
                                      production packages

  Object storage                      Stores source artwork, derived
                                      plates, previews and exports
  -----------------------------------------------------------------------

### 4.2 High-level system diagram

``` mermaid
flowchart LR
    U[Designer / Operator / Reviewer] --> WEB[Next.js Web Application]
    WEB --> API[FastAPI Backend]
    API --> DB[(PostgreSQL)]
    API --> OBJ[(Object Storage)]
    API --> Q[Redis Job Queue]
    Q --> W[Image Processing Worker]
    W --> OBJ
    W --> DB
    API --> EXP[Export Service]
    EXP --> OBJ
    OBJ --> WEB
    EXP --> DOWN[Customer Downstream Software]
```

### 4.3 Main system boundaries

-   **Web application:** User experience, canvas, job controls and
    review screens.
-   **API:** Authentication, authorization, project management, job
    orchestration and metadata.
-   **Image engine:** Palette analysis, mask generation and image
    operations.
-   **Worker system:** Executes long-running processing tasks.
-   **Storage:** Keeps original and derived image assets.
-   **Database:** Stores structured business and processing metadata.
-   **Export adapters:** Convert internal plate representations into
    supported output formats.

------------------------------------------------------------------------

## 5. Recommended Technology Stack

  -----------------------------------------------------------------------
  Layer                   Technology              Responsibility
  ----------------------- ----------------------- -----------------------
  Frontend                Next.js + React +       Browser application
                          TypeScript              

  UI styling              Tailwind CSS            Layout and styling

  Canvas/editor           Konva.js (or Fabric.js  Canvas rendering and
                          after a short technical editing interactions
                          comparison)             

  API backend             Python + FastAPI        REST API and
                                                  application services

  Image processing        OpenCV + NumPy + Pillow Image decoding, palette
                                                  analysis, masks and
                                                  pixel operations

  Database                PostgreSQL              Users, organizations,
                                                  jobs, revisions and
                                                  metadata

  ORM/migrations          SQLAlchemy + Alembic    Database access and
                                                  schema changes

  Queue/cache             Redis                   Job queue and
                                                  short-lived processing
                                                  state

  Worker                  Celery (or Dramatiq;    Background processing
                          select one for MVP)     

  Object storage          S3-compatible storage   Source files, plates,
                                                  previews and export
                                                  packages

  Testing                 Pytest + Playwright     Backend, engine and
                                                  browser tests

  Monitoring              Structured logs, Sentry Errors and operational
                          and metrics             visibility
  -----------------------------------------------------------------------

**MVP deployment note:** Local filesystem storage can be used during
local development. Keep a storage adapter interface so production object
storage can be introduced without rewriting application services.

------------------------------------------------------------------------

## 6. Logical Application Architecture

### 6.1 Frontend modules

``` text
apps/web/
  app/
    (auth)/
    dashboard/
    jobs/
    jobs/[jobId]/
    settings/
  components/
    layout/
    common/
    upload/
    canvas/
    dialogs/
  features/
    authentication/
    dashboard/
    projects/
    artwork-upload/
    palette/
    separation/
    editor/
    preflight/
    export/
    review/
  hooks/
  services/
    api-client.ts
    upload-service.ts
  state/
  types/
```

Frontend responsibilities:

-   Authenticate the user and maintain session state.
-   Display dashboard and job list.
-   Create jobs and upload source artwork.
-   Display image metadata and palette analysis.
-   Render composite and individual plate previews.
-   Provide canvas editing controls.
-   Display processing progress and errors.
-   Display preflight results.
-   Initiate exports and download completed packages.
-   Show revision and approval status.

The frontend must not implement authoritative image-processing
algorithms. It sends user operations to the backend and renders returned
previews or updated assets.

### 6.2 Backend modules

``` text
apps/api/
  app/
    main.py
    core/
      config.py
      security.py
      logging.py
      permissions.py
    api/
      routes/
      dependencies/
    models/
    schemas/
    repositories/
    services/
      auth/
      organizations/
      projects/
      artwork/
      jobs/
      palette/
      separations/
      revisions/
      preflight/
      exports/
      approvals/
    tasks/
    storage/
    database/
```

Backend responsibilities:

-   Validate requests and enforce permissions.
-   Create and update project/job records.
-   Manage upload metadata and storage references.
-   Queue long-running image-processing jobs.
-   Track processing status.
-   Coordinate image engine calls.
-   Create revisions and edit records.
-   Run preflight checks.
-   Create export jobs and manifests.
-   Maintain audit records.

### 6.3 Image engine modules

``` text
engines/
  palette/
    extraction.py
    quantization.py
    coverage.py
  separation/
    masks.py
    composite.py
    plate_metadata.py
  editor_ops/
    brush.py
    erase.py
    fill.py
    connected_components.py
    merge.py
    split.py
    recolour.py
    morphology.py
  repeat/
    tile_preview.py
    seam_checks.py
  color_management/
    profiles.py
    conversions.py
    delta_e.py
  preflight/
    dimensions.py
    alignment.py
    palette_checks.py
    region_checks.py
    report.py
  exporters/
    png_exporter.py
    tiff_exporter.py
    zip_exporter.py
    manifest_exporter.py
    psd_exporter.py
```

The `repeat`, advanced `color_management` and PSD exporters may remain
placeholders or future modules until their requirements are confirmed.
Do not build unneeded production functionality simply because a folder
exists.

### 6.4 Worker application

``` text
apps/workers/
  worker.py
  tasks/
    inspect_artwork.py
    analyze_palette.py
    generate_separations.py
    create_preview.py
    run_preflight.py
    build_export.py
```

Workers execute CPU-intensive tasks without keeping an HTTP request
open.

------------------------------------------------------------------------

## 7. Core Processing Architecture

### 7.1 Artwork intake pipeline

``` mermaid
flowchart TD
    A[User selects artwork] --> B[Upload API validates request]
    B --> C[Validate file signature and size]
    C --> D[Store immutable original]
    D --> E[Calculate checksum]
    E --> F[Inspect dimensions, mode, alpha and resolution metadata]
    F --> G[Create artwork record]
    G --> H[Return job and inspection details]
```

Validation requirements:

-   Check the actual file signature, not only the filename extension.
-   Enforce configured upload-size limits.
-   Reject corrupt or unsupported files.
-   Validate image dimensions and pixel count against configured safety
    limits.
-   Store the original without destructive normalization.
-   Calculate a cryptographic checksum, such as SHA-256.
-   Treat embedded DPI as metadata; do not infer physical output
    requirements when it is missing.
-   Record colour mode, alpha-channel presence and embedded profile
    metadata where available.

Initial formats: PNG and JPEG. TIFF and PSD should be added only after
library, performance and customer workflow validation.

### 7.2 Image normalization

Create a separate working representation for processing.

The normalization stage should: - Decode the image safely. - Preserve
original bytes separately. - Record source mode and metadata. - Apply a
documented working colour representation. - Handle alpha/transparency
explicitly. - Avoid silent colour correction. - Retain a mapping to the
original source asset.

Any conversion that changes pixel values must be recorded and visible
where it affects separation results.

### 7.3 Colour analysis pipeline

``` mermaid
flowchart TD
    A[Working image] --> B[Analyze colour distribution]
    B --> C{Analysis mode}
    C -->|Exact extraction| D[Extract exact colour values]
    C -->|Palette reduction| E[Quantize to selected palette size]
    D --> F[Build palette and coverage]
    E --> F
    F --> G[Display swatches, IDs and coverage]
    G --> H[User confirms or edits palette]
```

Two modes must remain distinct:

**Exact extraction** - Identify exact pixel values. - Suitable for
indexed and flat-colour artwork. - Preserve exact source colour values
in the working representation.

**Palette reduction / quantization** - Reduce near-colours to a smaller
palette. - May change the image appearance. - Must be explicitly
selected and reviewed by the user. - Record algorithm, palette size and
parameters.

Palette result fields: - Palette entry ID. - Colour value. - Display
name. - Pixel count. - Coverage percentage. - Locked/selected status. -
Exact or quantized origin.

### 7.4 Separation generation

For each confirmed palette entry, generate a mask.

A plate is conceptually:

``` text
Plate
  plate_id
  palette_entry_id
  width
  height
  pixel_mask
  name
  visibility
  revision_id
```

Core invariants:

1.  Every plate in a separation set has identical width and height.
2.  Every plate uses the same origin and coordinate system.
3.  No plate may be independently resized or shifted.
4.  Every plate is linked to the same source revision.
5.  The system records the palette and algorithm settings used.
6.  The composite preview is reproducible from the plate set and palette
    metadata.

For a basic exact-colour separation, a binary mask can indicate whether
each pixel belongs to a palette entry. Grayscale masks may be used later
for workflows that explicitly require tonal coverage. The representation
must be defined by the selected workflow, not assumed to be
interchangeable.

### 7.5 Composite reconstruction

The composite preview is generated from the plate set and palette
metadata.

It should support: - All plates visible. - Individual plate visibility
toggles. - Isolated plate view. - A configurable background for
transparency. - Side-by-side or quick switching between source and
separated preview.

The composite preview is a review aid. It does not by itself prove
production suitability.

------------------------------------------------------------------------

## 8. Separation Editor Architecture

### 8.1 Canvas responsibility

Konva.js (or a selected equivalent) handles visual interaction in the
browser:

-   Pan and zoom.
-   Display composite or individual plates.
-   Brush cursor and selection overlays.
-   Selection regions.
-   Plate visibility.
-   Fit-to-screen and pixel-level inspection.

The backend remains authoritative for saved image operations and
revision state.

### 8.2 Editing operation model

Represent edits as explicit operations rather than silently modifying
the original image.

Example operation record:

``` json
{
  "operation_id": "uuid",
  "revision_id": "uuid",
  "plate_id": "uuid",
  "operation_type": "brush",
  "parameters": {
    "size": 12,
    "value": 1
  },
  "created_by": "user-uuid",
  "created_at": "ISO-8601 timestamp"
}
```

This is an illustrative schema; exact fields may evolve.

Supported operation types: - Brush. - Erase. - Fill. - Connected-region
selection. - Merge plates. - Split plate/region. - Recolour/reassign
region. - Rename plate. - Visibility change.

### 8.3 Undo and redo

Recommended approach: - Maintain an ordered operation history per
revision. - Store operation parameters and affected plate. - Use
periodic snapshots/checkpoints for large images. - Undo by moving the
active history pointer or applying an inverse operation where safe. -
Redo by replaying the next operation. - Never mutate an already approved
revision.

For very large images, do not store an entire full-resolution image copy
for every small brush stroke. Benchmark patch-based history and periodic
snapshots.

### 8.4 Morphological operations

Dilation, erosion, opening and closing can change artwork geometry. They
must be: - Explicitly selected by the operator. - Previewed before
applying. - Recorded in edit history. - Excluded from automatic
production trapping unless validated for a particular process.

------------------------------------------------------------------------

## 9. Preflight Architecture

Preflight is a separate service that evaluates the current revision and
its configuration.

### 9.1 Initial checks

-   All plates have expected dimensions.
-   All plates share the same origin and coordinate system.
-   Empty plates are detected.
-   Unexpected palette entries are flagged.
-   Missing palette entries are flagged.
-   DPI and physical dimensions are checked when specified.
-   Suspicious isolated regions can be flagged.
-   Potential holes/gaps can be flagged where a reliable rule exists.

### 9.2 Result structure

Each check should return: - Check ID. - Status: `PASS`, `WARNING` or
`ERROR`. - Human-readable message. - Affected plate or region, if
known. - Suggested next action. - Whether the issue blocks export.

Warnings require operator attention but may not prevent export. Blocking
errors prevent export where a required structural or profile rule is
violated.

Do not create generic trapping, underbase, polarity or screen-count
checks until a validated profile defines the rules.

------------------------------------------------------------------------

## 10. Export Architecture

### 10.1 Export adapter pattern

Each output format should have a dedicated adapter that consumes a
validated internal plate representation.

``` mermaid
flowchart TD
    A[Approved or exportable revision] --> B[Preflight gate]
    B --> C[Export request]
    C --> D[Export orchestrator]
    D --> E[PNG adapter]
    D --> F[TIFF adapter]
    D --> G[Manifest adapter]
    E --> H[Package builder]
    F --> H
    G --> H
    H --> I[ZIP bundle]
    I --> J[Store export and update job]
```

### 10.2 Initial outputs

-   One PNG per plate.
-   One TIFF per plate, after encoding requirements are agreed.
-   Composite preview.
-   ZIP bundle.
-   JSON manifest.
-   CSV manifest.

### 10.3 Manifest fields

Recommended fields: - Job ID and project name. - Revision ID. - Source
checksum. - Plate ID and plate name. - Associated colour value. - Canvas
width and height. - DPI and physical dimensions only when specified. -
Export format. - Algorithm version. - Processing settings reference. -
Export timestamp. - Preflight report reference.

### 10.4 Future outputs

Layered PSD and multichannel PSD are separate export features. Each must
be tested against the target Photoshop versions and customer downstream
software. A layer-per-colour PSD, a spot-channel document and a set of
production positives are different workflows and must not be treated as
interchangeable.

Do not label generic PNG/TIFF files as machine-ready positives until the
customer has confirmed polarity, resolution, naming, dimensions and
downstream acceptance requirements.

------------------------------------------------------------------------

## 11. Data Architecture

### 11.1 Main entities

  Entity                   Purpose
  ------------------------ ------------------------------------------------------
  User                     Person using the application
  Organization             Tenant/workspace boundary
  OrganizationMembership   User role within an organization
  Project                  Artwork preparation project
  Job                      Specific production job or artwork intake
  ArtworkAsset             Immutable original or derived image asset
  ProcessingRun            One analysis/separation execution
  Palette                  Palette associated with a processing run or revision
  PaletteEntry             Individual colour and coverage metadata
  SeparationSet            Group of aligned plates generated together
  Plate                    One colour/channel mask
  Revision                 Saved state of a project/job
  EditOperation            Recorded manual correction
  PreflightReport          Results of validation checks
  Approval                 Review and approval decision
  Export                   Generated export package
  FactoryProfile           Validated process configuration
  AuditEvent               Record of important user/system actions

### 11.2 Relationship overview

``` mermaid
erDiagram
    ORGANIZATION ||--o{ ORGANIZATION_MEMBERSHIP : has
    USER ||--o{ ORGANIZATION_MEMBERSHIP : joins
    ORGANIZATION ||--o{ PROJECT : owns
    PROJECT ||--o{ JOB : contains
    JOB ||--o{ ARTWORK_ASSET : references
    JOB ||--o{ REVISION : has
    REVISION ||--o{ PROCESSING_RUN : records
    PROCESSING_RUN ||--|| PALETTE : creates
    PALETTE ||--o{ PALETTE_ENTRY : contains
    PROCESSING_RUN ||--|| SEPARATION_SET : generates
    SEPARATION_SET ||--o{ PLATE : contains
    REVISION ||--o{ EDIT_OPERATION : records
    REVISION ||--o{ PREFLIGHT_REPORT : checks
    REVISION ||--o{ APPROVAL : receives
    REVISION ||--o{ EXPORT : produces
    ORGANIZATION ||--o{ FACTORY_PROFILE : configures
```

### 11.3 Important data rules

-   Every tenant-owned record must include or resolve to an organization
    boundary.
-   API authorization must verify organization membership before
    accessing a record.
-   Original artwork assets are immutable.
-   Derived assets reference their source and processing run.
-   Revisions are traceable and should not be overwritten after
    approval.
-   Export records point to the exact revision and settings used.
-   Factory profiles are versioned; changing a profile must not silently
    change historical exports.
-   Store large image data in object storage, not as large binary
    columns in PostgreSQL.

### 11.4 Example core schema (conceptual)

``` text
organizations
  id
  name
  created_at

users
  id
  email
  password_hash_or_identity_provider_id
  created_at

organization_memberships
  id
  organization_id
  user_id
  role
  status

projects
  id
  organization_id
  name
  customer_reference
  created_by
  created_at
  updated_at

jobs
  id
  organization_id
  project_id
  status
  source_asset_id
  created_by
  created_at
  updated_at

artwork_assets
  id
  organization_id
  job_id
  asset_type
  storage_key
  original_filename
  mime_type
  file_size
  width
  height
  colour_mode
  has_alpha
  embedded_dpi_x
  embedded_dpi_y
  checksum_sha256
  created_at

revisions
  id
  organization_id
  job_id
  revision_number
  status
  source_revision_id
  created_by
  created_at

processing_runs
  id
  organization_id
  revision_id
  algorithm_name
  algorithm_version
  settings_json
  status
  started_at
  completed_at
  error_code

separation_sets
  id
  processing_run_id
  width
  height
  mask_representation
  created_at

plates
  id
  separation_set_id
  palette_entry_id
  name
  storage_key
  width
  height
  sort_order
  created_at

edit_operations
  id
  revision_id
  plate_id
  operation_type
  parameters_json
  sequence_number
  created_by
  created_at

preflight_reports
  id
  revision_id
  status
  results_json
  created_at

exports
  id
  revision_id
  export_type
  storage_key
  manifest_key
  status
  created_by
  created_at

audit_events
  id
  organization_id
  actor_user_id
  action
  entity_type
  entity_id
  metadata_json
  created_at
```

This is a conceptual starting schema, not a final migration.
Constraints, indexes, foreign keys, retention and exact normalization
should be designed during implementation.

------------------------------------------------------------------------

## 12. API Architecture

Use versioned REST endpoints under `/api/v1`. The API should return
structured errors and stable resource IDs.

### 12.1 Authentication and workspace

``` text
POST   /api/v1/auth/login
POST   /api/v1/auth/logout
GET    /api/v1/me
GET    /api/v1/organizations
GET    /api/v1/organizations/{organization_id}/members
```

Authentication provider and session strategy remain an implementation
decision. Passwords must never be stored in plaintext.

### 12.2 Projects and jobs

``` text
POST   /api/v1/projects
GET    /api/v1/projects
GET    /api/v1/projects/{project_id}
PATCH  /api/v1/projects/{project_id}

POST   /api/v1/projects/{project_id}/jobs
GET    /api/v1/jobs/{job_id}
PATCH  /api/v1/jobs/{job_id}
```

### 12.3 Artwork

``` text
POST   /api/v1/jobs/{job_id}/artwork
GET    /api/v1/artworks/{artwork_id}
GET    /api/v1/artworks/{artwork_id}/metadata
```

For larger files, consider a presigned object-storage upload flow after
the local MVP. The API should verify the completed upload before
creating a trusted artwork record.

### 12.4 Processing

``` text
POST   /api/v1/jobs/{job_id}/analysis
GET    /api/v1/processing-runs/{run_id}
POST   /api/v1/processing-runs/{run_id}/separations
GET    /api/v1/separation-sets/{separation_set_id}
GET    /api/v1/separation-sets/{separation_set_id}/plates
```

Long-running operations return a job/run ID. The client polls a status
endpoint initially. Server-sent events or WebSockets can be added if
live progress is needed.

### 12.5 Editing and revisions

``` text
POST   /api/v1/revisions
GET    /api/v1/revisions/{revision_id}
POST   /api/v1/revisions/{revision_id}/operations
POST   /api/v1/revisions/{revision_id}/undo
POST   /api/v1/revisions/{revision_id}/redo
```

The exact edit API should be designed around patch sizes, operation
batching and performance tests.

### 12.6 Preflight and exports

``` text
POST   /api/v1/revisions/{revision_id}/preflight
GET    /api/v1/preflight-reports/{report_id}

POST   /api/v1/revisions/{revision_id}/exports
GET    /api/v1/exports/{export_id}
GET    /api/v1/exports/{export_id}/download
```

### 12.7 API rules

-   Validate all request payloads.
-   Enforce organization-level authorization on every resource.
-   Use pagination for lists.
-   Use idempotency keys for retryable create/export operations where
    appropriate.
-   Return stable error codes and safe messages.
-   Never expose raw storage paths or credentials.
-   Do not trust organization IDs supplied by the browser without
    membership checks.

------------------------------------------------------------------------

## 13. Background Job Architecture

Image processing should run asynchronously.

### 13.1 Job lifecycle

``` text
QUEUED
  -> RUNNING
      -> SUCCEEDED
      -> FAILED
      -> CANCELLED
```

A job record should include: - Job/run ID. - Organization and initiating
user. - Task type. - Input asset/revision. - Settings reference. -
Status. - Progress stage or percentage where measurable. - Started and
completed timestamps. - Retry count. - Error code and safe error
message.

### 13.2 Worker execution rules

-   Workers retrieve input assets using authorized internal references.
-   Validate that input files still exist and match expected checksums.
-   Use temporary working directories with cleanup.
-   Write outputs to unique storage keys.
-   Update status only after durable output storage.
-   Make tasks idempotent where practical.
-   Retry transient infrastructure failures, not deterministic
    invalid-input failures.
-   Avoid exposing stack traces or internal file paths to users.
-   Apply memory and execution limits to large-image tasks.

### 13.3 Initial worker task sequence

1.  Inspect artwork.
2.  Analyse palette.
3.  Generate separation masks.
4.  Create composite and plate previews.
5.  Run preflight.
6.  Build export bundle.

Each stage should be independently testable.

------------------------------------------------------------------------

## 14. Storage Architecture

### 14.1 Asset categories

  Asset                      Storage treatment
  -------------------------- --------------------------------------------
  Original artwork           Immutable object
  Normalized working image   Derived object
  Palette metadata           Database record / JSON metadata
  Plate masks                Object storage
  Composite preview          Object storage
  Revision snapshots         Object storage plus database references
  Export package             Object storage
  Preflight report           Database record and optional JSON artifact

### 14.2 Object key convention

Use generated opaque identifiers rather than customer filenames as
storage keys.

Example:

``` text
organizations/{org_id}/jobs/{job_id}/
  originals/{asset_id}
  working/{processing_run_id}/working-image
  separations/{separation_set_id}/plates/{plate_id}.png
  previews/{revision_id}/composite.png
  exports/{export_id}/package.zip
  reports/{report_id}/preflight.json
```

Do not treat this example as a requirement to expose storage structure
to users.

### 14.3 Retention and deletion

Define: - How long source artwork is retained. - Whether deleted
projects enter a recovery period. - How exports and derived files are
deleted. - How organization offboarding works. - How backups are
retained and purged. - How customer deletion requests are verified.

These policies must be documented before commercial customer artwork is
stored.

------------------------------------------------------------------------

## 15. Security and Privacy Architecture

Textile artwork may be commercially sensitive.

Required controls:

-   Private-by-default object storage.
-   Tenant isolation in database queries and storage authorization.
-   Role-based access control.
-   Secure authentication and session handling.
-   TLS for network traffic.
-   Encryption at rest through the database/storage provider where
    available.
-   Short-lived signed download URLs where applicable.
-   Audit events for access to sensitive assets and production-critical
    changes.
-   Upload validation and safe image decoding.
-   Rate limits and request-size limits.
-   Secrets stored in environment/secret management, never committed to
    source control.
-   Backups and restore testing.
-   No use of customer artwork for AI training without explicit
    permission.

A UI-hidden button is not authorization. Permissions must be enforced by
the backend.

------------------------------------------------------------------------

## 16. UI Workspace Architecture

Recommended main screens:

1.  Dashboard.
2.  New Job / Upload.
3.  Separation Workspace.
4.  Palette and Plate Management.
5.  Preflight Report.
6.  Export and Download.
7.  Project and Revision History.
8.  Review and Approval.
9.  Organization Settings.

### Separation workspace layout

``` text
+------------------------------------------------------------------+
| Top bar: Job name | Revision | Save | Preflight | Export         |
+------------------+--------------------------------+--------------+
| Left panel       | Main canvas                    | Right panel  |
|                  |                                |              |
| Tools            | Composite / Plate preview      | Plate info   |
| Plate list       | Zoom / Pan                     | Colour data  |
| Visibility       | Selection overlays             | Tool options |
|                  |                                | History      |
+------------------+--------------------------------+--------------+
| Bottom status: dimensions | zoom | active plate | processing     |
+------------------------------------------------------------------+
```

UI principles: - Keep composite and individual plate inspection easy to
switch. - Show the active plate clearly. - Keep zoom and pan
predictable. - Avoid hiding production-critical settings. - Display
warnings near the relevant plate or job. - Make save/revision state
visible. - Support keyboard shortcuts after core interactions are
stable.

------------------------------------------------------------------------

## 17. Testing and Quality Strategy

### 17.1 Unit tests

Test: - Image metadata extraction. - Exact palette extraction. - Palette
coverage calculations. - Quantization behavior. - Mask generation. -
Composite reconstruction. - Plate alignment invariants. - Editing
operations. - Preflight checks. - Export encoding and manifest
generation.

### 17.2 Integration tests

Test: - Upload to storage and database record creation. - Queue dispatch
and worker completion. - Processing failure and retry handling. -
Revision persistence. - Preflight-to-export flow. - Organization-level
authorization. - Download permissions.

### 17.3 Accuracy tests

Build a reference dataset containing source artwork and
customer-approved separations.

Measure: - Pixel agreement. - Precision and recall. - Intersection over
Union (IoU). - Boundary mismatch. - Alignment. - Missing or extra
regions. - Operator correction time.

Do not invent a universal accuracy threshold. Agree acceptable mismatch
by artwork type and production process with the customer.

### 17.4 End-to-end tests

Use Playwright to test: - Login. - Create project/job. - Upload
artwork. - Review palette. - Generate separations. - Inspect plates. -
Perform edits. - Save revision. - Run preflight. - Export package. -
Download and inspect expected files.

### 17.5 Customer validation

Test exports in the customer's actual downstream application. A file
that looks correct in the browser is not sufficient evidence of
production compatibility.

------------------------------------------------------------------------

## 18. Performance and Scalability

### Initial strategy

-   Benchmark representative source artwork before selecting hard
    limits.
-   Process large files in background workers.
-   Avoid loading multiple full-resolution copies into browser memory.
-   Generate lower-resolution previews for interactive viewing.
-   Keep full-resolution masks for export.
-   Use tiled or region-based processing if memory benchmarks require
    it.
-   Track worker memory, task duration and failure rates.
-   Scale worker count independently from API instances.

Do not specify a maximum image size or processing-time SLA until the
sample dataset and deployment hardware are known.

### Later scaling options

-   Separate worker pools by task type.
-   Dedicated high-memory workers for very large artwork.
-   GPU workers only when a measured workload justifies them.
-   Object-storage lifecycle policies.
-   CDN delivery for safe preview assets.
-   Database read replicas or partitioning only when metrics justify
    them.

------------------------------------------------------------------------

## 19. Deployment Architecture

### 19.1 Local development

``` mermaid
flowchart TB
    DEV[Developer Browser] --> WEB[Next.js Dev Server]
    WEB --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> REDIS[(Redis)]
    API --> FS[Local Development Storage]
    REDIS --> WORKER[Celery Worker]
    WORKER --> FS
    WORKER --> PG
```

Recommended local services: - Next.js development server. - FastAPI
application. - PostgreSQL. - Redis. - Worker process. - Local asset
directory.

Docker Compose can be used to make local services reproducible.

### 19.2 Production starting point

-   Web frontend deployment.
-   API application deployment.
-   PostgreSQL managed database.
-   Redis managed service.
-   Object storage bucket with private access.
-   Separate worker process deployment.
-   Centralized logs and error monitoring.
-   Automated backups and restore procedure.

Start with a cloud pilot unless customer security or infrastructure
requirements dictate private deployment.

------------------------------------------------------------------------

## 20. Configuration and Environment Variables

Example variable names:

``` env
APP_ENV=development
API_V1_PREFIX=/api/v1

DATABASE_URL=
REDIS_URL=

STORAGE_BACKEND=local
LOCAL_STORAGE_PATH=./storage

OBJECT_STORAGE_ENDPOINT=
OBJECT_STORAGE_BUCKET=
OBJECT_STORAGE_ACCESS_KEY=
OBJECT_STORAGE_SECRET_KEY=

AUTH_SECRET=
CORS_ORIGINS=

MAX_UPLOAD_SIZE_MB=
MAX_IMAGE_PIXELS=
```

Rules: - Never commit real secrets. - Provide `.env.example` with
placeholder values. - Validate required configuration at startup. - Keep
customer-specific production settings in versioned database profiles,
not hard-coded environment variables.

------------------------------------------------------------------------

## 21. Observability and Operations

Track: - API request errors and latency. - Upload failures. - Processing
queue depth. - Worker task duration. - Worker memory use. - Processing
success/failure rate. - Export failures. - Storage usage. - Preflight
error frequency. - User-visible task status.

Use structured logs with correlation IDs linking: - API request. -
Job. - Processing run. - Revision. - Export.

Avoid logging image contents, credentials or unnecessary sensitive
customer metadata.

------------------------------------------------------------------------

## 22. Implementation Sequence

Build in dependency order.

  -----------------------------------------------------------------------
  Phase                   Scope                   Exit condition
  ----------------------- ----------------------- -----------------------
  0                       Customer workflow       Process, samples and
                          discovery               open questions
                                                  documented

  1                       Repository and          Web, API, DB and worker
                          development foundation  run locally

  2                       Artwork intake          Validated upload and
                                                  metadata inspection

  3                       Palette analysis        Exact extraction and
                                                  explicit quantization
                                                  modes tested

  4                       Separation engine       Aligned masks and
                                                  composite
                                                  reconstruction

  5                       Preview/editor          Composite and
                          foundation              individual plates
                                                  visible; core edits
                                                  work

  6                       Preflight               Structural checks and
                                                  report available

  7                       Export                  PNG/TIFF candidate
                                                  outputs, ZIP and
                                                  manifest

  8                       Projects and revisions  Save/reopen and
                                                  revision traceability

  9                       Customer pilot          Downstream
                                                  compatibility and
                                                  operator acceptance

  10                      Production expansion    Validated channeling,
                                                  factory profiles and
                                                  repeat tools

  11                      SaaS hardening          Team workflows,
                                                  monitoring, security
                                                  and scale
  -----------------------------------------------------------------------

Do not begin advanced AI development before the deterministic separation
workflow has been validated on real customer artwork.

------------------------------------------------------------------------

## 23. Open Technical Decisions

The following require customer or engineering validation:

  Decision                                           Status
  -------------------------------------------------- -------------------------
  First supported printing process                   OPEN
  Target machine/production line                     OPEN
  Downstream application/RIP                         OPEN
  Required output format and exact export contract   OPEN
  Positive/negative polarity                         OPEN
  Target DPI and physical dimensions                 OPEN
  Maximum screen/ink count                           OPEN
  Trapping and overlap rules                         OPEN
  Underbase/base behavior                            OPEN
  Repeat types and measurement rules                 OPEN
  Colour profile and measurement conditions          OPEN
  Layered PSD or multichannel PSD requirement        OPEN
  Maximum upload size and pixel count                Benchmark required
  Authentication provider                            Engineering decision
  Cloud versus private deployment                    Customer validation
  Celery versus Dramatiq                             Technical spike
  Konva.js versus Fabric.js                          Editor proof of concept

------------------------------------------------------------------------

## 24. Architecture Risks and Mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Wrong production assumptions        Keep machine-specific behavior
                                      behind validated profiles

  Memory pressure on large images     Background workers, benchmarks and
                                      tiled processing

  Browser canvas performance          Preview proxies and
                                      server-authoritative
                                      full-resolution edits

  Tenant data leakage                 Backend authorization,
                                      tenant-scoped queries and storage
                                      controls

  Non-reproducible output             Store source checksum, algorithm
                                      version and settings

  Edit history becomes too large      Patch history and periodic
                                      snapshots

  Export looks right but fails        Test actual target software and
  downstream                          customer fixtures

  AI changes design intent            Keep AI suggestions separate and
                                      require operator approval

  Premature architecture complexity   Modular monolith and independently
                                      scalable workers
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 25. Definition of Technical Readiness

The initial architecture is ready for a supervised customer pilot when:

1.  Source artwork is preserved and traceable.
2.  Palette analysis is reproducible.
3.  Generated plates have identical dimensions and alignment.
4.  Composite and individual plate previews work.
5.  Operators can correct separations and save revisions.
6.  Preflight detects agreed structural issues.
7.  Exports include the agreed files and manifest.
8.  Exports open in the target downstream software.
9.  Organization access controls protect customer artwork.
10. Processing failures are visible, logged and recoverable.

**Technical success is not measured by the number of frameworks or AI
models used. It is measured by a repeatable workflow that produces
operator-approved outputs accepted by the customer's actual production
environment.**

------------------------------------------------------------------------

## 26. Source and Assumption Notes

This architecture is derived from the Textile Studio Master Product
Requirements & Technical Project Blueprint, Version 1.0, especially its
sections on: - Essential separation workflow distinctions. - Functional
requirements. - Recommended technical architecture. - Image-processing
strategy. - Factory profiles and production configuration. - UI
screens. - Security and privacy. - Validation metrics and MVP roadmap.

Technology-specific details, API routes, conceptual database entities,
job states and implementation patterns in this document are engineering
recommendations that elaborate the source blueprint. They are not claims
that the factory has confirmed those specifications.

The original blueprint explicitly treats the exact printing process,
machine, downstream software, screen count, trapping, underbase,
polarity, DPI, repeat rules and accepted export formats as items
requiring customer validation.

**Related artifact:** `Textile_Studio_PRD_v1.0.md`\
**Next recommended artifact:** Software Requirements Specification (SRS)
and API/database implementation specifications.
