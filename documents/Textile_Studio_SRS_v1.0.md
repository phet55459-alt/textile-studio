# TEXTILE STUDIO
## Software Requirements Specification (SRS)

**Document version:** 1.0  
**Status:** Proposed software requirements specification  
**Product:** Textile Studio (provisional name)  
**Product type:** B2B SaaS — Industrial Textile Artwork Preparation  
**Source basis:** Textile Studio Master Product Requirements & Technical Project Blueprint v1.0; Textile Studio PRD v1.0; Technical Architecture Document v1.0; Security and Access Control Document v1.0; Frontend Specification v1.0; Feature Ticket List v1.0  
**Prepared for:** Product, design, frontend, backend, image-processing, QA and security teams

---

## 1. Introduction

### 1.1 Purpose

This Software Requirements Specification defines the expected behavior, interfaces, data, quality requirements and release boundaries of Textile Studio.

It is intended to provide a shared, testable reference for:
- Product planning and scope control.
- UI/UX design and frontend implementation.
- Backend and image-processing implementation.
- API and data-model design.
- Quality assurance and acceptance testing.
- Security and access-control review.
- Pilot evaluation with a textile customer.

This document describes requirements; it does not claim that the system has already been implemented, audited, certified or validated for a particular factory or machine.

### 1.2 Product scope

Textile Studio is a browser-based artwork preparation workspace for textile designers and prepress teams. The system supports artwork intake, colour analysis, palette review, colour separation, plate inspection and correction, preflight checks, revision tracking and export.

The central product principle is:

> Automate repetitive artwork preparation while keeping production-critical decisions visible, editable and reviewable.

The first release must focus on one validated customer workflow and a reliable export accepted by the customer's downstream application.

### 1.3 Intended audience

- Product owner / founder
- Textile designers
- Prepress operators
- Production managers and reviewers
- UI/UX designers
- Frontend developers
- Backend developers
- Image-processing engineers
- QA engineers
- Security and platform engineers
- Pilot customer stakeholders

### 1.4 Document conventions

- **FR** — Functional Requirement
- **NFR** — Non-Functional Requirement
- **IR** — Interface Requirement
- **DR** — Data Requirement
- **SEC** — Security Requirement
- **AC** — Acceptance criterion
- **P0** — Required for MVP
- **P1** — Planned production workflow expansion
- **P2** — Advanced/future capability
- **OPEN** — Requires customer, product or technical decision

The word **shall** indicates a mandatory requirement for the stated release. **Should** indicates a recommended requirement subject to release planning. **May** indicates an optional capability.

### 1.5 Source and decision policy

The source project documents describe a proposed product and architecture. Where the documents identify an item as open, candidate, planned or subject to customer validation, this SRS preserves that status. This document does not invent machine parameters, factory settings, export polarity, production tolerances or customer-specific acceptance thresholds.

---

## 2. Overall Description

### 2.1 Product perspective

Textile Studio is a multi-organization web application with:
- A browser frontend.
- A versioned REST API.
- Persistent project, job, asset, palette, plate, revision, preflight and export records.
- Private object storage for source artwork and generated files.
- Asynchronous workers for expensive image-processing and export tasks.
- A database for application metadata and workflow state.

The proposed architecture is a modular monolith with asynchronous image-processing workers. The frontend is not the authoritative implementation of colour extraction, mask generation, preflight or export algorithms.

### 2.2 Product objectives

The system shall:
1. Allow a user to upload real textile artwork.
2. Analyse artwork colours and present a reviewable palette.
3. Generate aligned masks/plates for selected colours.
4. Allow an operator to inspect composite and individual plates.
5. Allow manual correction while preserving alignment.
6. Run basic structural preflight checks.
7. Save work as traceable revisions.
8. Export files and metadata in a customer-agreed format.
9. Protect confidential customer artwork.
10. Support measurable pilot evaluation against a real workflow.

### 2.3 Product boundaries

#### Included in MVP (R1)
- Authentication and organization/workspace context.
- Role-aware application navigation.
- Dashboard and project/job management.
- PNG/JPEG artwork upload and metadata inspection.
- Colour analysis and palette review.
- Exact colour extraction and user-controlled palette reduction.
- Aligned colour mask/plate generation.
- Composite and individual plate preview.
- Plate visibility and isolation.
- Core editing: brush, eraser, fill, connected-region selection, merge, split, region reassignment/recolour, plate rename and swatch metadata.
- Zoom, pan, fit-to-screen, pixel inspection.
- Undo/redo and saved revision state.
- Basic preflight with warnings and blocking errors.
- PNG/TIFF plate export subject to confirmed export contract.
- ZIP package, composite preview and JSON/CSV manifest.
- Save, reopen and basic revision history.
- Tenant isolation, private file access and critical audit events.
- Processing status, recoverable error handling and pilot QA.

#### Planned for later releases
**P1 / R2**
- Validated factory/machine profiles.
- Named spot-channel workflow and channel ordering.
- Repeat inspection and tiled preview.
- Batch processing.
- Extended team review and approval workflow.

**P2 / R3**
- Colourways and reusable palette libraries.
- Advanced colour management and reference-based colour matching.
- Motif/object extraction and vectorization.
- AI-assisted cleanup suggestions.
- Repeat design tools, workflow automation, integrations and enterprise deployment options.

#### Explicitly not included in MVP unless separately validated
- Generic machine-ready positive/negative output.
- Unvalidated trapping, underbase/base, halftone or registration behavior.
- Automatic production certification.
- General-purpose AI image generation as the core product.
- Layered PSD or multichannel PSD export without downstream validation.
- Factory-specific output assumptions not confirmed by a customer.

### 2.4 User classes and roles

Roles are assigned per organization. A user may belong to multiple organizations; permissions are evaluated within the active organization.

| Role | Main responsibilities | Expected access |
|---|---|---|
| Owner/Admin | Manage workspace, members, settings and organization resources | Organization administration and permitted project access |
| Designer | Create jobs, upload artwork, analyse colours and prepare designs | Create/edit permitted projects and revisions |
| Prepress Operator | Inspect plates, correct artwork, run preflight and export | Production preparation actions on permitted jobs |
| Reviewer/Approver | Review submitted revisions and provide decisions | View/review/approve permitted revisions |
| Viewer | Inspect projects and approved outputs | Read-only access |

Exact role permissions, project assignment rules and self-approval policy shall be finalized in the permission matrix.

### 2.5 Operating environment

- Modern desktop web browsers supported by the product release.
- Desktop-first editor due to precision artwork manipulation.
- Tablet support through collapsible panels/drawers where practical.
- Mobile support focused on browsing, status, preview and review; full precision editing is not guaranteed.
- Backend API under `/api/v1` as proposed by the architecture.
- Private object storage and background processing infrastructure.

Exact browser versions, upload limits, image dimensions and deployment topology are OPEN decisions.

### 2.6 Assumptions and dependencies

- A customer workflow and downstream application will be identified before production export behavior is finalized.
- Representative artwork and approved reference separations can be obtained with appropriate permission.
- Backend services expose stable IDs, structured errors and processing status.
- Image-processing results are authoritative; frontend previews reflect confirmed backend/engine results.
- Storage, retention, backup and deletion policies will be established before production customer data is onboarded.
- Production profile settings are customer/process-specific and require validation.

---

## 3. System Workflow

The expected core workflow is:

1. User signs in and selects/opens an organization workspace.
2. User creates a project or production job.
3. User uploads source artwork.
4. System validates the file and displays metadata.
5. User selects or confirms the separation workflow.
6. System analyses artwork colours.
7. User reviews and adjusts the palette.
8. System generates one mask/plate per selected colour.
9. User inspects the composite preview.
10. User inspects individual plates.
11. User corrects artwork using editor tools.
12. User runs preflight checks.
13. User saves a revision.
14. User submits for review where required.
15. User exports the agreed files/package.
16. User can reopen the job and review its history.

---

## 4. Functional Requirements

### 4.1 Authentication and workspace

**FR-AUTH-001 (P0):** The system shall allow an authorized user to authenticate using the selected authentication method.

**FR-AUTH-002 (P0):** The system shall allow an authenticated user to sign out and invalidate the active session according to the authentication design.

**FR-AUTH-003 (P0):** The system shall load the user's profile and organization memberships.

**FR-AUTH-004 (P0):** The system shall display the active organization/workspace.

**FR-AUTH-005 (P0):** If multi-organization membership is enabled, the system shall allow the user to switch organizations they belong to.

**FR-AUTH-006 (P0):** The system shall evaluate access according to organization membership and role.

**FR-AUTH-007 (P0):** The system shall handle expired sessions and revoked membership by clearing protected client state and returning the user to an appropriate access screen.

**FR-AUTH-008 (P0):** The system shall not allow a user to elevate their own role through the frontend.

### 4.2 Project and job management

**FR-PROJ-001 (P0):** The system shall allow an authorized user to create a project.

**FR-PROJ-002 (P0):** The system shall allow a user to create a production job associated with a project or workspace according to the selected data model.

**FR-PROJ-003 (P0):** The system shall allow a user to enter a project name and/or customer/job reference.

**FR-PROJ-004 (P0):** The system shall list projects/jobs accessible to the current user.

**FR-PROJ-005 (P0):** The system shall display job status and relevant update information.

**FR-PROJ-006 (P0):** The system shall allow authorized users to reopen an existing job.

**FR-PROJ-007 (P0):** The system shall support the proposed statuses Draft, Processing, Needs Review, Approved, Exported and Archived, or map to an agreed backend status model.

**FR-PROJ-008 (P0):** The system shall retain job linkage to source artwork, separation sets, revisions, preflight reports and exports.

**FR-PROJ-009 (P1):** The system should support project/job search and filtering by status where backend capabilities are available.

### 4.3 Artwork upload and inspection

**FR-UP-001 (P0):** The system shall support PNG and JPEG/JPG upload in the MVP.

**FR-UP-002 (P0):** The system shall provide file picker and drag-and-drop upload interaction.

**FR-UP-003 (P0):** The system shall validate file type, file signature, integrity and configured size limits.

**FR-UP-004 (P0):** The system shall reject unsupported or corrupt files with actionable error feedback.

**FR-UP-005 (P0):** The system shall display upload progress and failure status; cancellation shall be supported where the upload service permits it.

**FR-UP-006 (P0):** The system shall display filename, file size, width, height, pixel dimensions, colour mode and transparency information when available.

**FR-UP-007 (P0):** The system shall read and display resolution metadata when present.

**FR-UP-008 (P0):** The system shall preserve the original uploaded artwork as an immutable source asset.

**FR-UP-009 (P0):** The system shall create or retain a source checksum/identifier for traceability.

**FR-UP-010 (P0):** The system shall associate uploaded artwork with the active organization, project/job and creator.

**FR-UP-011 (P1):** TIFF and PSD input may be added after format-specific validation.

### 4.4 Colour analysis and palette

**FR-COL-001 (P0):** The system shall analyze uploaded artwork and identify its colour information.

**FR-COL-002 (P0):** The system shall generate a palette from the analysis result.

**FR-COL-003 (P0):** The system shall display palette swatches, names/IDs, HEX and RGB values.

**FR-COL-004 (P0):** The system shall display pixel coverage and percentage coverage when returned by the analysis engine.

**FR-COL-005 (P0):** The system shall allow authorized users to rename palette entries.

**FR-COL-006 (P0):** The system shall allow users to select and deselect palette entries for separation.

**FR-COL-007 (P0):** The system shall allow selected palette entries to be merged.

**FR-COL-008 (P0):** The system shall allow palette entries to be locked during palette optimization where supported.

**FR-COL-009 (P0):** The system shall distinguish exact colour extraction from palette reduction/quantization.

**FR-COL-010 (P0):** Exact extraction shall preserve original colour values for extraction.

**FR-COL-011 (P0):** Palette reduction shall be user-controlled and shall clearly indicate that artwork pixels may change.

**FR-COL-012 (P0):** The system shall not silently modify the original artwork during palette reduction.

**FR-COL-013 (P1):** The system may support manual palette entry/import after scope and format are confirmed.

### 4.5 Separation generation

**FR-SEP-001 (P0):** The system shall generate one mask/plate for each selected colour or channel in the chosen workflow.

**FR-SEP-002 (P0):** Every generated plate shall have identical canvas dimensions.

**FR-SEP-003 (P0):** Every generated plate shall share the same pixel alignment and origin.

**FR-SEP-004 (P0):** The system shall provide a composite preview reconstructed from plate data and palette metadata.

**FR-SEP-005 (P0):** The system shall provide individual plate previews.

**FR-SEP-006 (P0):** The system shall support plate visibility and individual plate isolation.

**FR-SEP-007 (P0):** The system shall support configured background/transparency handling.

**FR-SEP-008 (P0):** The system shall link generated separation outputs to the source artwork and job.

**FR-SEP-009 (P0):** The system shall record algorithm version and processing settings for each generated separation/revision.

**FR-SEP-010 (P0):** Expensive separation generation shall run asynchronously and provide a processing-run identifier/status.

**FR-SEP-011 (P0):** Failed separation generation shall not corrupt source artwork or previously approved revisions.

### 4.6 Separation editor

**FR-EDIT-001 (P0):** The system shall provide a focused separation workspace with plate list, canvas, tool controls, plate information and job/revision status.

**FR-EDIT-002 (P0):** The system shall support zoom, pan, fit-to-screen and pixel-level inspection.

**FR-EDIT-003 (P0):** The system shall provide brush and eraser tools with adjustable size.

**FR-EDIT-004 (P0):** The system shall support region fill and connected-region selection according to the image engine's supported behavior.

**FR-EDIT-005 (P0):** The system shall support merging plates.

**FR-EDIT-006 (P0):** The system shall support splitting a colour/plate into separate plates through a defined operation.

**FR-EDIT-007 (P0):** The system shall allow selected regions to be reassigned to another plate/colour.

**FR-EDIT-008 (P0):** The system shall allow plate names and supported swatch metadata to be edited.

**FR-EDIT-009 (P0):** The system shall distinguish active editing plate from plate visibility state.

**FR-EDIT-010 (P0):** The system shall support undo and redo for confirmed supported edit operations.

**FR-EDIT-011 (P0):** Undo/redo state shall reflect the authoritative operation history.

**FR-EDIT-012 (P0):** Editing shall preserve plate dimensions and alignment.

**FR-EDIT-013 (P0):** The system shall provide a checkerboard or configurable background for transparent areas.

**FR-EDIT-014 (P0):** The system shall keep source artwork immutable while edits apply to derived plate/revision data.

**FR-EDIT-015 (P0):** The system shall show pending operation, success and failure states and shall not present unconfirmed engine results as saved data.

### 4.7 Preflight and quality checks

**FR-PF-001 (P0):** The system shall provide preflight checks for plate dimensions.

**FR-PF-002 (P0):** The system shall check plate alignment and origin consistency.

**FR-PF-003 (P0):** The system shall flag empty plates where applicable.

**FR-PF-004 (P0):** The system shall flag unexpected colours or missing palette entries where configured.

**FR-PF-005 (P0):** The system shall check target DPI and physical dimensions when those requirements are specified.

**FR-PF-006 (P0):** The system should flag suspicious tiny isolated regions and unintended holes/gaps where feasible.

**FR-PF-007 (P0):** The system shall separate warnings from blocking errors.

**FR-PF-008 (P0):** The system shall attach a preflight report to the relevant revision/export.

**FR-PF-009 (P0):** Export shall be blocked when required blocking errors remain.

**FR-PF-010 (P0):** The system shall not describe generic preflight as physical print-quality certification.

### 4.8 Export and production handoff

**FR-EXP-001 (P0):** The system shall support export of individual aligned PNG plates.

**FR-EXP-002 (P0):** The system shall support TIFF plate export when confirmed by the first export contract.

**FR-EXP-003 (P0):** The system shall support a ZIP package containing the agreed plate files, composite preview and manifest.

**FR-EXP-004 (P0):** The system shall generate JSON and CSV manifest formats.

**FR-EXP-005 (P0):** The manifest shall include, where applicable, job ID, revision ID, plate name, colour value, dimensions, DPI when specified, export timestamp, algorithm version and processing settings.

**FR-EXP-006 (P0):** Every export shall be linked to the exact revision used to create it.

**FR-EXP-007 (P0):** The system shall display export queued/running/completed/failed states.

**FR-EXP-008 (P0):** The system shall provide authorized download only after successful export.

**FR-EXP-009 (P0):** Download access shall use an authorized private flow, such as expiring signed links where appropriate.

**FR-EXP-010 (P0):** Export shall preserve agreed dimensions and alignment.

**FR-EXP-011 (P0):** Generic raster output shall not be labeled machine-ready positive/negative unless the production specification is validated.

**FR-EXP-012 (P1/P2):** Layered PSD and multichannel PSD are separate features requiring downstream application/version validation.

### 4.9 Saving, revisions and history

**FR-REV-001 (P0):** The system shall allow authorized users to save job settings and separation/edit state as a revision.

**FR-REV-002 (P0):** The system shall show Saving, Saved, Unsaved and Save Failed states.

**FR-REV-003 (P0):** A revision shall be linked to source checksum, algorithm version and relevant processing settings.

**FR-REV-004 (P0):** The system shall allow users to view revision history.

**FR-REV-005 (P0):** The system shall display revision identifier/number, creator and timestamp.

**FR-REV-006 (P0):** Approved revisions shall remain unchanged.

**FR-REV-007 (P0):** The system shall preserve traceability of production-critical edits and settings.

**FR-REV-008 (P1):** The system shall support submission of a specific revision for review.

**FR-REV-009 (P1):** The system shall support revision-specific review notes and approval/rejection decisions.

**FR-REV-010 (P1):** Review decisions shall record reviewer, timestamp and decision.

**FR-REV-011 (P1):** Revision comparison may show metadata and plate-level differences.

### 4.10 Organization administration and audit

**FR-ORG-001 (P0):** Every organization shall have isolated projects, jobs, assets, plates, revisions and exports.

**FR-ORG-002 (P0):** Every protected API operation shall enforce user identity, organization membership, role and resource access.

**FR-ORG-003 (P0):** Artwork and generated files shall be private by default.

**FR-ORG-004 (P0):** The system shall record critical events such as upload, export/download, approval and permission changes.

**FR-ORG-005 (P0):** Audit events shall include actor, organization, action, target and timestamp where applicable.

**FR-ORG-006 (P1):** Owner/Admin shall be able to list organization members and manage roles according to the confirmed membership workflow.

**FR-ORG-007 (P1):** The system shall prevent users from elevating their own role.

**FR-ORG-008 (P2):** If AI artwork training is offered, the system shall require explicit authorized opt-in and record consent changes. If training is not implemented, no training-consent control shall be displayed.

---

## 5. Non-Functional Requirements

### 5.1 Security and privacy

**NFR-SEC-001:** All customer artwork and derived production assets shall be treated as confidential business information.

**NFR-SEC-002:** Tenant isolation shall be enforced at the backend and storage layers, not only in UI routing.

**NFR-SEC-003:** Upload validation shall include file type/signature, integrity and configured size limits.

**NFR-SEC-004:** Credentials, secrets, signed URLs and artwork contents shall not be written to application logs.

**NFR-SEC-005:** Download links shall be authorized and time-limited where signed URLs are used.

**NFR-SEC-006:** Customer artwork shall not be used for AI model training without explicit customer opt-in under clear terms.

**NFR-SEC-007:** Retention, deletion, backup and recovery policies shall be documented before production onboarding.

### 5.2 Reliability and data integrity

**NFR-REL-001:** A failed processing job shall not corrupt original source files or approved revisions.

**NFR-REL-002:** Source artwork shall remain immutable after upload.

**NFR-REL-003:** All plates in a separation set shall share canvas dimensions and alignment.

**NFR-REL-004:** Processing and export operations shall be traceable to source, revision, algorithm version and settings.

**NFR-REL-005:** Failed operations shall expose safe error details and recoverable retry behavior where supported.

### 5.3 Performance

**NFR-PERF-001:** Expensive analysis, separation, preflight and export operations shall execute asynchronously where required.

**NFR-PERF-002:** The interface shall remain responsive while background processing is active.

**NFR-PERF-003:** The system shall show progress when available; otherwise it shall show a clear indeterminate processing state.

**NFR-PERF-004:** Performance targets and upload/image limits shall be established using representative customer artwork; no universal numeric target is specified until benchmarking.

### 5.4 Usability and accessibility

**NFR-UX-001:** The editor shall prioritize desktop precision workflows.

**NFR-UX-002:** Tablet layouts shall allow panels to collapse into drawers or tabs where feasible.

**NFR-UX-003:** Mobile shall prioritize browsing, status, preview and review; full precision editing is not guaranteed.

**NFR-UX-004:** Every major workflow shall provide loading, empty, error, permission and processing states.

**NFR-UX-005:** Palette reduction shall be clearly distinguished from exact extraction.

**NFR-UX-006:** The interface shall not imply that generic previews or preflight results certify physical print quality.

**NFR-UX-007:** Keyboard accessibility, visible focus, labels and appropriate contrast shall be supported for standard application controls; canvas-specific accessibility behavior shall be documented.

### 5.5 Maintainability and architecture

**NFR-MAINT-001:** The frontend shall use the agreed TypeScript/React architecture and a consistent API client boundary.

**NFR-MAINT-002:** Image-processing algorithms shall remain separate from UI rendering and interaction state.

**NFR-MAINT-003:** The system shall use stable resource identifiers and structured API errors.

**NFR-MAINT-004:** The system shall support automated unit, integration and end-to-end testing.

**NFR-MAINT-005:** The initial architecture should remain a modular monolith with asynchronous workers unless scale or deployment requirements justify a change.

---

## 6. External Interface Requirements

### 6.1 User interface

The system shall provide:
- Authentication and workspace selection.
- Dashboard and project/job list.
- Project/job creation and details.
- Artwork upload and metadata inspection.
- Colour analysis and palette review.
- Separation workspace with composite and individual plate views.
- Editor tools and plate inspector.
- Preflight report.
- Export configuration, progress and download.
- Revision history.
- Role-gated settings and member administration as released.

### 6.2 API interface

The architecture proposes versioned REST endpoints under `/api/v1`. The final API contract shall define request/response schemas, authorization, error codes, pagination, idempotency and processing status.

Expected endpoint groups:
- Authentication and user/workspace.
- Projects and jobs.
- Artwork upload and metadata.
- Analysis and processing runs.
- Separation sets and plates.
- Revisions and edit operations.
- Undo/redo.
- Preflight reports.
- Exports and downloads.
- Members, roles and audit events.

Endpoint paths in the architecture are proposals and must be reconciled with the final API specification.

### 6.3 File interface

**MVP input:** PNG, JPEG/JPG.  
**MVP candidate output:** aligned PNG or TIFF per plate, ZIP package, composite preview, JSON/CSV manifest.

TIFF output, layered/multichannel PSD, machine-ready positives and any format-specific channel/polarity behavior require validation against the customer's downstream software.

### 6.4 Processing interface

The frontend shall:
- Submit processing requests.
- Receive a run identifier.
- Poll or subscribe to run status using the agreed API mechanism.
- Display queued/running/completed/failed state.
- Retrieve result metadata and previews.
- Avoid treating optimistic client state as authoritative processing output.

---

## 7. Data Requirements

### 7.1 Core entities

The system is expected to manage at least the following conceptual entities:

- User
- Organization
- Organization Membership / Role
- Project
- Job
- Artwork Asset
- Artwork Metadata
- Analysis Run
- Palette / Palette Entry
- Separation Set
- Plate
- Revision
- Edit Operation
- Preflight Report / Issue
- Export / Export Asset
- Review / Approval
- Audit Event
- Factory Profile (later release)

### 7.2 Data relationships

- Organization owns projects/jobs and organization-scoped resources.
- Project contains one or more jobs according to final data model.
- Job references immutable source artwork.
- Analysis run references source artwork and analysis settings.
- Separation set references analysis/palette and generated plates.
- Plate belongs to a separation set and maintains shared dimensions/alignment.
- Revision references source, separation state, operations and settings.
- Preflight report references a revision.
- Export references an exact revision and export configuration.
- Review/approval references a specific revision.
- Audit event references actor, organization and target resource where applicable.

### 7.3 Data integrity requirements

- Stable IDs shall be used for API resources.
- Original source files shall not be overwritten.
- Approved revisions shall be immutable.
- Derived files shall be linked to source and revision.
- Relevant algorithm version and settings shall be retained.
- Tenant ownership shall be checked for every protected resource.

---

## 8. System States and Error Handling

### 8.1 Job status

Proposed status lifecycle:

`Draft → Processing → Needs Review → Approved → Exported → Archived`

Actual transitions may vary by workflow and shall be finalized in the backend state model.

### 8.2 Processing states

Analysis, separation, preflight and export shall support:
- Queued
- Running
- Succeeded
- Failed
- Cancelled, where supported

### 8.3 Error requirements

- Invalid upload: identify the issue and supported formats.
- Processing failure: preserve source and existing revisions; show safe failure information.
- Permission failure: do not disclose protected resource details.
- Session expiration: clear protected state and require reauthentication.
- Export failure: do not expose a download link to an incomplete file.
- Save failure: retain unsaved state where feasible and show that the save did not succeed.
- Network interruption: allow status refresh/retry according to operation semantics.

---

## 9. Acceptance and Verification

### 9.1 MVP acceptance scenario

The MVP is acceptable for pilot evaluation when an authorized user can:

1. Sign in and access the correct organization.
2. Create a project/job.
3. Upload representative PNG/JPEG artwork.
4. Inspect source metadata.
5. Run colour analysis.
6. Review and adjust the palette.
7. Generate aligned colour plates.
8. Inspect composite and individual plates.
9. Perform supported manual corrections.
10. Undo/redo edits.
11. Run preflight and understand warnings/blocking issues.
12. Save and reopen a revision.
13. Export the agreed files/package and manifest.
14. Open the export in the customer's actual downstream application.
15. Complete the workflow without cross-tenant access or source/revision corruption.

### 9.2 Required test categories

- Functional tests for each FR group.
- Unit tests for client state, validation and operation mapping.
- Integration tests for API and processing status.
- Canvas/editor interaction tests.
- Export format and manifest validation.
- Cross-tenant and role authorization tests.
- Upload security and corrupt-file tests.
- Failure recovery and revision integrity tests.
- End-to-end workflow tests.
- Pilot validation using approved customer artwork and downstream software.

### 9.3 Product success evidence

The first release should demonstrate:
- Useful colour separations on representative artwork.
- Aligned plates.
- Operator ability to inspect and correct output.
- Basic structural checks.
- Saved, traceable revisions.
- Export accepted by the agreed downstream application.
- Measurable preparation-time improvement and customer acceptance.

No universal accuracy, time-saving or production-readiness guarantee is specified by this SRS.

---

## 10. Open Decisions and Constraints

The following items must be resolved through discovery or technical validation:

1. First customer process and target downstream application.
2. Accepted export contract, file naming and package structure.
3. Supported upload size and maximum image dimensions.
4. Exact resolution/DPI and physical-dimension requirements.
5. Authentication provider and account registration/invitation model.
6. Multi-organization support in the first release.
7. Final role permissions and project assignment rules.
8. Save/autosave model and operation batching.
9. Canvas rendering strategy for large images and masks.
10. Konva.js versus Fabric.js after a technical comparison.
11. Exact preflight checks and which are blocking.
12. Approval workflow and self-approval policy.
13. Retention, deletion, backup and recovery policy.
14. Factory profile fields and machine-specific settings.
15. Whether TIFF export is required in the first pilot.
16. Whether spot channels, polarity, trapping, base/ground or registration controls are required.
17. Whether AI assistance is in scope and its consent/data policy.

These decisions shall not be silently replaced with generic textile-production assumptions.

---

## 11. Release Traceability

| Requirement area | MVP | Later release |
|---|---:|---:|
| Authentication and organization context | R1 | — |
| Projects/jobs and artwork upload | R1 | Additional formats |
| Metadata and source preservation | R1 | — |
| Colour analysis and palette | R1 | Palette libraries/colourways |
| Aligned separation masks and preview | R1 | Validated channel workflows |
| Manual plate editing | R1 | Advanced vector/motif tools |
| Preflight | R1 | Customer-specific expanded checks |
| PNG/TIFF, ZIP and manifest | R1 | PSD/multichannel/format-specific exporters |
| Save and revision history | R1 | Revision comparison and extended review |
| Tenant isolation and private files | R1 | Enterprise controls as supported |
| Factory/machine profiles | — | R2 |
| Spot channels and channel order | — | R2 |
| Repeat inspection | — | R2 |
| Batch processing | — | R2 |
| Colourways and advanced colour matching | — | R3 |
| AI-assisted cleanup | — | R3 |
| Integrations/enterprise deployment | — | R3 |

---

## 12. Glossary

| Term | Meaning in this SRS |
|---|---|
| Artwork | Original textile design file uploaded by the user |
| Palette | Set of colour entries identified or selected for processing |
| Exact extraction | Colour extraction that preserves original colour values |
| Quantization / palette reduction | Process that reduces colour count and may change pixels |
| Plate / mask | Per-colour or per-channel image used for inspection and production preparation |
| Composite preview | Visual reconstruction from selected plates and palette metadata |
| Separation set | Collection of aligned plates generated from artwork/settings |
| Revision | Traceable saved state of the job, settings and edits |
| Preflight | Structural validation of artwork/plates against configured requirements |
| Export manifest | Metadata describing the exported job/revision/plates |
| Tenant | Organization/workspace boundary for data and access |
| Downstream application | Customer's software used to consume exported production files |

---

## 13. Document Control

| Version | Date | Description |
|---|---|---|
| 1.0 | 2026-11-27 | Initial SRS compiled from Textile Studio project requirements and supporting specifications |

**Document status:** Proposed. Requirements should be reviewed with the first pilot customer and updated when workflow, export and production constraints are confirmed.
