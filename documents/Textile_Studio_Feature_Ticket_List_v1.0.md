# TEXTILE STUDIO
## Feature Ticket List / Product Backlog

**Version:** 1.0  
**Status:** Initial engineering backlog — proposed  
**Product:** Textile Studio (provisional)  
**Basis:** Master Product Requirements & Technical Project Blueprint v1.0, PRD v1.0, Technical Architecture Document v1.0, Security & Access Control v1.0, and Frontend Specification v1.0.

---

## 1. Purpose and Backlog Rules

This document converts the Textile Studio requirements into implementation-ready feature tickets for product, design, frontend, backend, image-engine, QA and security work.

### Ticket conventions

- **ID:** Stable ticket identifier. Keep IDs when tickets are moved or renamed.
- **Priority:** `P0` = required for first usable MVP; `P1` = production workflow expansion; `P2` = advanced platform.
- **Release:** `R0` = discovery/feasibility; `R1` = MVP; `R2` = production workflow; `R3` = broader textile platform.
- **Type:** `Discovery`, `Feature`, `Engineering`, `Security`, `QA`.
- **Dependencies:** Tickets that should be completed first or provide required capabilities.
- **Acceptance criteria:** Observable conditions for considering the ticket complete.

This is a proposed backlog, not a claim that all requirements have been validated with a factory. Production settings, machine profiles and customer-specific output requirements remain subject to discovery.

## 2. Release Overview

| Release | Goal | Exit evidence |
|---|---|---|
| R0 — Discovery & feasibility | Confirm one customer workflow and collect reference artwork/output | Workflow map, sample set, downstream software, accepted output specification |
| R1 — MVP | Upload, analyse, separate, edit, preflight, save and export | Operator can complete a representative job and downstream software opens the agreed output |
| R2 — Production workflow | Validated profiles, spot channels, repeat checks, review/approval and batch jobs | Customer-approved production workflow and tests |
| R3 — Advanced textile platform | Colourways, libraries, advanced colour management, motif/vector tools and automation | Validated demand and separate feature specifications |

## 3. Definition of Done (applies to every ticket)

- Acceptance criteria are met and reviewed.
- Errors and loading/processing states are handled.
- Permissions are enforced by the backend; frontend controls are permission-aware.
- Relevant automated tests are added or updated.
- No source artwork or approved revision is overwritten by a failed operation.
- User-facing wording does not claim production certification unless validated.
- Changes are documented where they affect workflow, settings or exported files.

---

# EPIC TS-E01 — Customer Discovery and Production Feasibility

## TS-001 — Map the first customer production workflow
- **Priority:** P0 | **Release:** R0 | **Type:** Discovery
- **Owner:** Product / Founder
- **Story:** As the product team, we need to understand the exact first printing workflow so that the MVP produces useful outputs rather than generic files.
- **Acceptance criteria:**
  - Interview a textile designer, prepress operator and production manager.
  - Record process type, machine/line and downstream software.
  - Document current manual separation steps and common correction work.
  - Document how the customer judges a correct separation.
  - Identify one narrow workflow for the first prototype.
- **Dependencies:** None

## TS-002 — Collect approved source and separated artwork fixtures
- **Priority:** P0 | **Release:** R0 | **Type:** Discovery
- **Story:** As an engineer, I need representative source files and approved outputs to build and test against real production expectations.
- **Acceptance criteria:**
  - Obtain 5–10 representative source artworks where customer permission permits.
  - Obtain corresponding approved separated plates and accepted export package where available.
  - Record relevant settings, known defects and manual corrections.
  - Store fixtures securely with agreed confidentiality/usage terms.
  - Include flat-colour, complex, anti-aliased and other representative cases as available.
- **Dependencies:** TS-001

## TS-003 — Confirm first export contract and downstream application
- **Priority:** P0 | **Release:** R0 | **Type:** Discovery
- **Story:** As a prepress operator, I need exported files to match the format and structure accepted by my downstream software.
- **Acceptance criteria:**
  - Confirm first accepted file format(s), naming convention and package structure.
  - Confirm dimensions, resolution, colour/plate naming and polarity only where applicable.
  - Record whether positive/negative output is required.
  - Obtain or create a customer-approved export fixture.
  - Mark any unconfirmed production parameters as OPEN.
- **Dependencies:** TS-001

## TS-004 — Establish baseline and pilot success measures
- **Priority:** P0 | **Release:** R0 | **Type:** Discovery
- **Story:** As the product owner, I need a baseline to determine whether Textile Studio saves time and produces accepted output.
- **Acceptance criteria:**
  - Record current manual preparation time for agreed sample jobs.
  - Define how assisted correction time will be measured.
  - Define comparison against approved reference separations.
  - Define downstream export acceptance and operator feedback capture.
  - Do not set universal accuracy or time-saving guarantees from demo data.
- **Dependencies:** TS-002

---

# EPIC TS-E02 — Application Foundation and Workspace Access

## TS-010 — Set up web application foundation
- **Priority:** P0 | **Release:** R1 | **Type:** Engineering
- **Story:** As a user, I need a stable web application shell to access Textile Studio features.
- **Acceptance criteria:**
  - Create Next.js, React and TypeScript application.
  - Configure shared UI components and Tailwind CSS.
  - Configure routing, environment configuration and API client boundary.
  - Include global loading, error and not-found handling.
  - Add basic automated build and lint checks.
- **Dependencies:** None

## TS-011 — Implement secure sign-in and sign-out
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an authorized user, I need to sign in and end my session securely.
- **Acceptance criteria:**
  - Implement the authentication method selected for MVP.
  - Show safe validation and authentication errors.
  - Prevent duplicate login submission.
  - Logout invalidates the session and clears protected client state.
  - Expired sessions redirect to sign-in without exposing protected data.
- **Dependencies:** TS-010; authentication provider decision

## TS-012 — Load user profile and active workspace
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a user, I need to know which organization/workspace I am working in.
- **Acceptance criteria:**
  - Load the authenticated user and organization memberships.
  - Show active organization in the application shell.
  - Support organization selection if multi-organization membership is enabled.
  - Clear organization-scoped cached data when switching workspace.
  - Backend authorization remains authoritative.
- **Dependencies:** TS-011

## TS-013 — Enforce role-aware navigation and actions
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an organization member, I should only see actions appropriate to my role.
- **Acceptance criteria:**
  - Support Owner/Admin, Designer, Prepress Operator, Reviewer/Approver and Viewer role presentation.
  - Hide or disable restricted actions with clear explanation where appropriate.
  - Viewer cannot access edit controls.
  - Designer cannot access organization/member administration unless separately authorized.
  - Unauthorized API responses are handled safely; UI checks are not treated as security enforcement.
- **Dependencies:** TS-012; permission matrix confirmation

## TS-014 — Build dashboard and job list
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer/operator, I need to find recent jobs and start a new one quickly.
- **Acceptance criteria:**
  - Dashboard shows recent jobs and their status.
  - Provide a New Job action.
  - Job list displays name/reference, status, latest revision and updated date when available.
  - Search and status filtering are supported when API capabilities are available.
  - Include loading, empty, no-results, error and retry states.
- **Dependencies:** TS-010, TS-012

---

# EPIC TS-E03 — Projects, Jobs and Source Artwork

## TS-020 — Create and reopen project/job
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need to create a production job and reopen it later.
- **Acceptance criteria:**
  - Create a project/job with name and customer/job reference.
  - Associate it with the active organization and owner/creator.
  - Reopen an existing permitted job.
  - Display project/job status.
  - Use the agreed status model: Draft, Processing, Needs Review, Approved, Exported, Archived, with backend mapping as needed.
- **Dependencies:** TS-012, TS-014

## TS-021 — Upload PNG/JPEG artwork
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need to upload artwork to a job for preparation.
- **Acceptance criteria:**
  - Accept PNG and JPEG/JPG in the initial MVP.
  - Provide file picker and drag/drop.
  - Validate file type/signature and file integrity.
  - Display upload progress and failure state; cancellation where supported.
  - Reject unsupported or corrupt files with actionable feedback.
  - Preserve the uploaded original as an immutable source asset.
- **Dependencies:** TS-020

## TS-022 — Inspect and display source metadata
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need to confirm artwork properties before processing.
- **Acceptance criteria:**
  - Display filename, file size, width/height, pixel count and colour mode.
  - Detect transparency/alpha.
  - Display resolution metadata when present.
  - Show source checksum/identifier where useful.
  - Warn about insufficient resolution only when output dimensions/DPI requirements are known.
- **Dependencies:** TS-021

## TS-023 — Preserve source and link derived assets
- **Priority:** P0 | **Release:** R1 | **Type:** Engineering
- **Story:** As an operator, I need the original artwork preserved while generated assets are linked to the job and revision.
- **Acceptance criteria:**
  - Original source is never overwritten by analysis, edits or export.
  - Store source checksum and metadata.
  - Link generated previews, plates and exports to source/job/revision.
  - Failed processing leaves original and approved revisions intact.
  - Asset access is organization-scoped.
- **Dependencies:** TS-021, TS-020

---

# EPIC TS-E04 — Colour Analysis and Palette

## TS-030 — Run colour analysis
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need the application to identify artwork colours so I can choose the separation palette.
- **Acceptance criteria:**
  - Trigger colour analysis for uploaded artwork.
  - Show queued/running/completed/failed states.
  - Return detected colours and associated statistics.
  - Analysis is reproducible from recorded source and settings.
  - Long-running analysis does not block the browser interface.
- **Dependencies:** TS-021, TS-023

## TS-031 — Display palette values and coverage
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need to inspect colour entries and their coverage.
- **Acceptance criteria:**
  - Show swatch, palette ID/name, HEX and RGB values.
  - Show pixel coverage and percentage coverage when returned.
  - Distinguish exact colour entries from approximate/quantized entries.
  - Support selecting/deselecting palette entries.
  - Show empty/error states for missing palette data.
- **Dependencies:** TS-030

## TS-032 — Support exact colour extraction
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer working with flat-colour artwork, I need exact colour extraction that preserves original values.
- **Acceptance criteria:**
  - Exact mode preserves source colour values for extraction.
  - User can identify exact mode before processing.
  - No silent quantization occurs.
  - Known flat-colour test fixtures produce expected palette entries.
- **Dependencies:** TS-030

## TS-033 — Support user-controlled palette reduction
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to reduce the palette to a chosen number of colours when artwork contains near-colours.
- **Acceptance criteria:**
  - User selects the target palette size.
  - UI clearly states that quantization may alter artwork pixels.
  - Locked colours remain protected during optimization where supported.
  - Preview/result can be reviewed before separation.
  - Original artwork remains unchanged.
- **Dependencies:** TS-030, TS-031

## TS-034 — Rename, merge and lock palette entries
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need to organize palette entries before generating plates.
- **Acceptance criteria:**
  - Rename palette entries.
  - Merge selected palette entries.
  - Lock/unlock entries during palette optimization.
  - Update palette statistics after supported changes.
  - Preserve explicit user changes in job settings/revision data.
- **Dependencies:** TS-031

## TS-035 — Confirm palette and generate separation request
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to confirm the palette used to create plates.
- **Acceptance criteria:**
  - User selects the colours to separate.
  - User can review selected palette and analysis mode.
  - Separation request records palette, mode and settings.
  - Show processing state and errors.
  - Prevent accidental duplicate submissions where possible.
- **Dependencies:** TS-032, TS-033, TS-034

---

# EPIC TS-E05 — Separation Generation and Preview

## TS-040 — Generate aligned colour masks/plates
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need one mask/plate per selected colour.
- **Acceptance criteria:**
  - Generate one mask/plate per selected palette entry.
  - Every plate has identical canvas width and height.
  - Every plate uses the same origin and pixel coordinate system.
  - Plate records include ID, name, colour, dimensions, visibility and revision linkage.
  - Algorithm version and processing settings are recorded.
- **Dependencies:** TS-035

## TS-041 — Generate composite preview
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to see the separated plates reconstructed as a composite.
- **Acceptance criteria:**
  - Composite is reconstructed from plate data and palette metadata.
  - Plate visibility changes update the composite.
  - Composite preview is linked to the current separation/revision.
  - Preview does not modify source or plate data.
- **Dependencies:** TS-040

## TS-042 — View and inspect individual plates
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need to inspect each plate independently.
- **Acceptance criteria:**
  - User can select a plate from the plate list.
  - Show plate name, colour and dimensions.
  - Switch between plates without losing job context.
  - Support zoom and pixel-level inspection.
  - Plate preview remains aligned to the shared canvas.
- **Dependencies:** TS-040

## TS-043 — Implement separation workspace shell
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need a focused workspace for inspecting and correcting artwork.
- **Acceptance criteria:**
  - Left panel contains tools and plate list.
  - Center contains composite/individual canvas.
  - Right panel contains plate information and tool options.
  - Top bar shows job/revision, save state, undo/redo, preflight and export.
  - Bottom status area shows dimensions, zoom, active plate and processing state.
  - Panels can collapse or adapt for smaller screens.
- **Dependencies:** TS-041, TS-042

---

# EPIC TS-E06 — Separation Editor

## TS-050 — Implement canvas navigation and inspection
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to navigate large artwork accurately.
- **Acceptance criteria:**
  - Support zoom, pan and fit-to-screen.
  - Display current zoom and canvas dimensions.
  - Provide pixel-level inspection.
  - Show checkerboard/configurable background for transparency.
  - Do not apply plate-specific transforms that break alignment.
- **Dependencies:** TS-043

## TS-051 — Implement brush and eraser
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need to add or remove mask pixels to correct a plate.
- **Acceptance criteria:**
  - Brush paints/adds pixels to the active plate.
  - Eraser removes pixels from the active plate.
  - Brush size is adjustable and visible.
  - Active tool and cursor state are clear.
  - Operation is submitted/confirmed by the edit engine and updates preview.
- **Dependencies:** TS-040, TS-043, TS-050

## TS-052 — Implement fill and connected-region selection
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to fill or select connected regions for efficient correction.
- **Acceptance criteria:**
  - Fill works on the selected plate/region according to engine behavior.
  - Connected-region selection identifies a connected area.
  - UI indicates active selection and target plate.
  - Invalid selection states disable the action with explanation.
  - Edits preserve canvas alignment.
- **Dependencies:** TS-051

## TS-053 — Merge and split plates
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need to combine or divide plates when correcting colour structure.
- **Acceptance criteria:**
  - Merge selected plates into a resulting plate.
  - Split a plate/colour into separate plates using supported operation.
  - Preserve dimensions and alignment.
  - Confirm structural/destructive actions.
  - Update plate list, palette linkage and composite preview.
- **Dependencies:** TS-040, TS-043

## TS-054 — Recolour/reassign selected regions
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need to move a selected region to another colour/plate.
- **Acceptance criteria:**
  - Reassign selected region to a target plate/colour.
  - Update affected plate masks and composite.
  - Keep operation traceable in revision history.
  - Preserve alignment and source artwork.
- **Dependencies:** TS-052, TS-053

## TS-055 — Rename plates and edit swatch metadata
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need meaningful plate names and editable colour metadata.
- **Acceptance criteria:**
  - Rename a plate.
  - Edit supported swatch metadata.
  - Plate name/metadata appears consistently in plate list, inspector and export manifest.
  - Invalid metadata is rejected with clear feedback.
- **Dependencies:** TS-040

## TS-056 — Plate visibility and isolation
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to hide plates or inspect one plate in isolation.
- **Acceptance criteria:**
  - Visibility toggle controls composite contribution.
  - Active editing plate is separate from visibility state.
  - Isolate action opens individual plate view.
  - Return to composite without losing selected plate/context.
- **Dependencies:** TS-041, TS-042

## TS-057 — Implement undo/redo and edit operation history
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to reverse and restore edits safely.
- **Acceptance criteria:**
  - Undo and redo reflect the authoritative operation history.
  - Controls are disabled when no operation is available.
  - Preview reflects confirmed undo/redo results.
  - Failed edits do not corrupt the operation stack.
  - Structural and pixel operations remain traceable.
- **Dependencies:** TS-051, TS-052, TS-053, TS-054

---

# EPIC TS-E07 — Preflight and Quality Validation

## TS-060 — Run structural preflight checks
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need basic structural issues detected before export.
- **Acceptance criteria:**
  - Check plate dimensions.
  - Check alignment and origin consistency.
  - Flag unexpected empty plates.
  - Flag unexpected colours or missing palette entries where configured.
  - Check target DPI/physical dimensions when specified.
  - Flag suspicious tiny isolated regions and potential holes/gaps where feasible.
- **Dependencies:** TS-040

## TS-061 — Display preflight report and severity
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to understand which issues require attention and which prevent export.
- **Acceptance criteria:**
  - Display pass/warning/blocking error results.
  - Show issue details and recommended action.
  - Link plate-specific issues to the relevant plate when possible.
  - Allow preflight to be rerun.
  - Associate report with the current revision.
- **Dependencies:** TS-060

## TS-062 — Gate export on blocking preflight errors
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a production operator, I need blocking structural problems prevented from being exported accidentally.
- **Acceptance criteria:**
  - Export is blocked when required blocking errors exist.
  - Warnings are shown before export.
  - Any warning override follows documented policy and is auditable.
  - UI does not claim preflight certifies print quality.
- **Dependencies:** TS-061

---

# EPIC TS-E08 — Export and Production Handoff

## TS-070 — Export individual PNG plates
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need portable raster files for individual plates.
- **Acceptance criteria:**
  - Export selected/all plates as PNG according to the agreed MVP contract.
  - Preserve canvas dimensions and alignment.
  - Include plate name/metadata in file naming where agreed.
  - Export references the exact revision.
  - Download is authorized and private.
- **Dependencies:** TS-040, TS-062

## TS-071 — Export individual TIFF plates
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a prepress operator, I need TIFF plate files if accepted by the target workflow.
- **Acceptance criteria:**
  - TIFF export follows the confirmed customer format requirements.
  - Preserve dimensions and alignment.
  - Export references the exact revision.
  - Validate output in target downstream software before pilot release.
- **Dependencies:** TS-003, TS-040, TS-062

## TS-072 — Build ZIP export package
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need a complete package containing the agreed plate files and supporting assets.
- **Acceptance criteria:**
  - Package contains selected plate exports, composite preview and manifest as agreed.
  - File structure and naming follow confirmed export contract.
  - Package generation runs asynchronously when needed.
  - Failed package generation is recoverable and does not alter source/revision.
- **Dependencies:** TS-070, TS-071, TS-073

## TS-073 — Generate JSON and CSV manifests
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a production team, I need export metadata to trace the files to their job and settings.
- **Acceptance criteria:**
  - Include job ID, project name, revision ID, plate name, colour value, dimensions, DPI when specified, export timestamp, algorithm version and processing settings where applicable.
  - JSON and CSV outputs are valid and documented.
  - Manifest does not include secrets or private storage paths.
  - Manifest is linked to the export record.
- **Dependencies:** TS-040, TS-070

## TS-074 — Export progress, status and secure download
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a user, I need to know when an export is ready and download it securely.
- **Acceptance criteria:**
  - Show queued/running/completed/failed states.
  - Provide download action only after successful completion and authorization.
  - Use expiring signed links where appropriate.
  - Do not expose raw object-storage paths.
  - Record export/download events through backend audit functionality.
- **Dependencies:** TS-072, TS-073

---

# EPIC TS-E09 — Projects, Revisions and Review

## TS-080 — Save job settings and revision
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As a designer, I need to save my work and reopen the job without losing the separation state.
- **Acceptance criteria:**
  - Save job settings, palette/separation settings and edit operations according to backend revision model.
  - Show Saved, Unsaved, Saving and Save Failed states.
  - Original artwork remains immutable.
  - Save links revision to source checksum, algorithm version and settings.
  - Handle save failure without falsely showing success.
- **Dependencies:** TS-020, TS-023, TS-057

## TS-081 — View revision and job history
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need to inspect previous versions and reproduce a prior job state.
- **Acceptance criteria:**
  - Show revision ID/number, creator and timestamp.
  - Show revision status and associated exports where available.
  - Reopen a permitted revision for inspection.
  - Approved revisions remain unchanged.
  - Production-critical changes are traceable.
- **Dependencies:** TS-080

## TS-082 — Compare revisions
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a production manager, I need to compare revisions to understand changes.
- **Acceptance criteria:**
  - Select two permitted revisions.
  - Show available metadata and plate-level differences.
  - Clearly identify source revision for each preview.
  - Do not imply pixel comparison is a production quality verdict.
- **Dependencies:** TS-081

## TS-083 — Submit revision for review
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a designer/operator, I need to submit a specific revision for review.
- **Acceptance criteria:**
  - Submit a saved revision.
  - Record submitter and timestamp.
  - Show Needs Review state.
  - Submitted revision is identifiable and protected from silent overwrite.
  - Reviewer access is permission-scoped.
- **Dependencies:** TS-081, TS-013

## TS-084 — Review, approve/reject and add notes
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a reviewer, I need to approve a revision or request changes with notes.
- **Acceptance criteria:**
  - Reviewer can inspect the submitted revision and preflight report.
  - Reviewer can approve or reject/request changes and add notes.
  - Record reviewer identity, decision and timestamp.
  - Approval is revision-specific.
  - Self-approval policy is enforced according to organization configuration.
  - Approval does not claim physical print quality certification.
- **Dependencies:** TS-083

---

# EPIC TS-E10 — Security, Organization Administration and Audit

## TS-090 — Enforce organization-level tenant isolation
- **Priority:** P0 | **Release:** R1 | **Type:** Security
- **Story:** As a customer, I need my organization’s artwork and job data isolated from other customers.
- **Acceptance criteria:**
  - Project/job/artwork/plate/export queries are tenant-scoped.
  - Storage access is organization-scoped.
  - Cross-tenant ID manipulation returns no protected data.
  - Add automated cross-tenant authorization tests.
- **Dependencies:** TS-011, TS-012

## TS-091 — Secure artwork upload and download
- **Priority:** P0 | **Release:** R1 | **Type:** Security
- **Story:** As a customer, I need confidential artwork protected throughout file handling.
- **Acceptance criteria:**
  - Validate file signature, size and supported format.
  - Private-by-default storage.
  - Authorized download only.
  - Expiring signed URLs where appropriate.
  - No public artwork URLs or sensitive file data in logs.
- **Dependencies:** TS-021, TS-023, TS-074

## TS-092 — Implement audit events for critical actions
- **Priority:** P0 | **Release:** R1 | **Type:** Security
- **Story:** As an organization admin, I need traceability for important job and access changes.
- **Acceptance criteria:**
  - Record upload, export/download, approval, permission changes and production-critical setting changes.
  - Audit record includes actor, organization, action, target and timestamp.
  - Audit data is protected against unauthorized modification.
  - Do not log artwork contents, credentials or signed URLs.
- **Dependencies:** TS-090

## TS-093 — Manage organization members and roles
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As an Owner/Admin, I need to manage workspace membership and access.
- **Acceptance criteria:**
  - List members and role/status.
  - Invite/remove members and change roles according to confirmed workflow.
  - Confirm sensitive changes.
  - Prevent users from elevating their own role.
  - Refresh/revoke affected access after membership changes.
- **Dependencies:** TS-013, TS-090

## TS-094 — Provide explicit AI artwork training consent controls
- **Priority:** P2 | **Release:** R3 | **Type:** Security
- **Story:** As an organization owner, I need clear control over whether customer artwork may be used for model training if such a feature exists.
- **Acceptance criteria:**
  - Uploading artwork does not imply consent.
  - Consent is explicit, informed and organization-authorized.
  - Display current server-backed consent state.
  - Record consent changes in audit history.
  - If training is not implemented, no training-consent UI is shown.
- **Dependencies:** AI/training feature decision

---

# EPIC TS-E11 — Reliability, Performance and Quality

## TS-100 — Run expensive image operations asynchronously
- **Priority:** P0 | **Release:** R1 | **Type:** Engineering
- **Story:** As a user, I need long-running image tasks to complete without holding an HTTP request or freezing the UI.
- **Acceptance criteria:**
  - Analysis, separation, preflight and export use background processing where required.
  - API returns a run/job identifier.
  - Frontend can retrieve processing status.
  - Failed tasks expose safe error details and retry state where supported.
  - Source artwork and approved revisions remain safe after failure.
- **Dependencies:** TS-030, TS-040

## TS-101 — Display processing progress and recoverable errors
- **Priority:** P0 | **Release:** R1 | **Type:** Feature
- **Story:** As an operator, I need visibility into task progress and failure recovery.
- **Acceptance criteria:**
  - Display queued/running/succeeded/failed states.
  - Show progress when worker reports it; otherwise show a clear indeterminate state.
  - Provide retry only for retryable operations.
  - Avoid duplicate operations on repeated clicks.
  - Preserve job context when a task fails.
- **Dependencies:** TS-100

## TS-102 — Benchmark representative artwork and large-file behavior
- **Priority:** P0 | **Release:** R1 | **Type:** QA
- **Story:** As the engineering team, we need performance evidence on realistic customer files.
- **Acceptance criteria:**
  - Benchmark upload, metadata inspection, analysis, separation, preview, editing and export.
  - Use agreed representative sample files.
  - Record dimensions, colour count, runtime and memory where measured.
  - Set practical limits based on results rather than unsupported assumptions.
  - UI remains responsive during background processing.
- **Dependencies:** TS-002, TS-100

## TS-103 — Validate separation accuracy against approved references
- **Priority:** P0 | **Release:** R1 | **Type:** QA
- **Story:** As a product team, we need to measure separation output against customer-approved results.
- **Acceptance criteria:**
  - Compare generated plates with approved reference separations.
  - Measure pixel agreement and relevant region differences as agreed.
  - Verify dimensions and alignment.
  - Record operator corrections.
  - Do not claim universal accuracy from a small dataset.
- **Dependencies:** TS-002, TS-040

## TS-104 — Complete MVP end-to-end workflow tests
- **Priority:** P0 | **Release:** R1 | **Type:** QA
- **Story:** As a release owner, I need evidence that a user can complete the core workflow.
- **Acceptance criteria:**
  - Test login/workspace, create job, upload, analyse, generate, edit, preflight, save and export.
  - Test invalid/corrupt uploads and processing failures.
  - Test role restrictions and cross-tenant access.
  - Test undo/redo and revision persistence.
  - Test exported package in the agreed downstream application using customer fixtures.
- **Dependencies:** MVP P0 feature tickets

---

# EPIC TS-E12 — Production Workflow Expansion

## TS-110 — Create validated factory/machine profiles
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a prepress operator, I need reusable settings for a confirmed factory/machine workflow.
- **Acceptance criteria:**
  - Profile fields are based on customer-confirmed process requirements.
  - Profile includes relevant process/machine, dimensions, resolution, colour/screen count, order and export settings.
  - Trapping, base/ground and polarity are only available when validated.
  - Profile has version, owner/approver and change history.
  - Applying a profile displays the settings being applied; no hidden defaults.
- **Dependencies:** TS-001, TS-003

## TS-111 — Implement validated spot-channel workflow
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a prepress operator, I need named spot channels for each screen/ink when the target process requires them.
- **Acceptance criteria:**
  - Support channel names, count, order and role according to validated workflow.
  - Reordering does not lose channel identity.
  - Channel workflow remains distinct from simple colour-layer export.
  - Channel output is tested in the customer’s downstream software.
  - Do not enable unvalidated positive/negative or trapping behavior.
- **Dependencies:** TS-110

## TS-112 — Implement repeat inspection and tiled preview
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a textile designer/operator, I need to inspect repeat dimensions and possible seam issues.
- **Acceptance criteria:**
  - Display repeat dimensions and boundary when configured.
  - Support only repeat types confirmed by the target customer.
  - Show tiled preview across a grid.
  - Show seam/edge continuity warnings where supported.
  - Clearly state that visual tiling alone does not certify production correctness.
- **Dependencies:** TS-001, TS-020

## TS-113 — Implement batch processing
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a high-volume print house, I need to process multiple jobs with a validated workflow.
- **Acceptance criteria:**
  - User can select multiple eligible jobs/artworks.
  - Apply a confirmed processing configuration.
  - Show per-item queued/running/succeeded/failed state.
  - Failed items can be reviewed/retried without corrupting successful outputs.
  - Respect tenant permissions and workload limits.
- **Dependencies:** TS-100, TS-110

## TS-114 — Implement team review and approval workflow
- **Priority:** P1 | **Release:** R2 | **Type:** Feature
- **Story:** As a production manager, I need revision review and approval with accountability.
- **Acceptance criteria:**
  - Submit a revision for review.
  - Reviewer identity, decision, notes and timestamp are recorded.
  - Approved revision is protected.
  - Changes requested lead to a new revision or defined revision state.
  - Approval status is visible in job history.
- **Dependencies:** TS-083, TS-084

---

# EPIC TS-E13 — Advanced Textile Capabilities

## TS-120 — Add colourways and palette libraries
- **Priority:** P2 | **Release:** R3 | **Type:** Feature
- **Story:** As a textile designer, I need to save and reuse palettes or create alternate colourways.
- **Acceptance criteria:**
  - Save reusable palette entries/library items.
  - Apply a palette to eligible artwork.
  - Create and compare colourway variants.
  - Preserve original artwork and source revision.
  - Validate colour handling with customer reference requirements.
- **Dependencies:** TS-031, TS-034

## TS-121 — Add advanced colour management and colour matching
- **Priority:** P2 | **Release:** R3 | **Type:** Feature
- **Story:** As a production team, I need colour matching based on an agreed reference and measurement method.
- **Acceptance criteria:**
  - Support only agreed colour profiles/reference systems.
  - Display reference and measurement conditions.
  - Provide matching results and limitations.
  - Validate with customer-approved samples.
  - Do not promise physical colour accuracy based only on monitor preview.
- **Dependencies:** TS-001, TS-120

## TS-122 — Add motif/object extraction and vectorization
- **Priority:** P2 | **Release:** R3 | **Type:** Feature
- **Story:** As a designer, I need to extract motifs or convert selected artwork to vector form for further editing.
- **Acceptance criteria:**
  - Define supported artwork types and expected output.
  - Keep extracted objects separate from production separation workflow.
  - Allow operator review and correction.
  - Do not make AI output authoritative for production pixels.
  - Validate output on customer samples.
- **Dependencies:** TS-002

## TS-123 — Add AI-assisted cleanup suggestions
- **Priority:** P2 | **Release:** R3 | **Type:** Feature
- **Story:** As an operator, I need optional suggestions for difficult cleanup regions.
- **Acceptance criteria:**
  - Suggestions are visually distinct from committed edits.
  - Operator must accept/reject suggestions.
  - Accepted changes are recorded as revision operations.
  - AI does not silently alter production geometry.
  - Artwork training use requires explicit customer opt-in.
- **Dependencies:** TS-057, TS-094

## TS-124 — Add workflow automation and integrations
- **Priority:** P2 | **Release:** R3 | **Type:** Feature
- **Story:** As an enterprise print house, I need to connect Textile Studio to agreed upstream/downstream workflows.
- **Acceptance criteria:**
  - Integration scope and APIs are defined per customer use case.
  - Access uses scoped credentials and auditable actions.
  - Automation cannot bypass review or validated production rules.
  - Failures and retries are visible.
  - Enterprise deployment requirements are separately assessed.
- **Dependencies:** TS-110, TS-113

---

## 4. Suggested Implementation Order

1. Complete TS-001 to TS-004 discovery before locking production behavior.
2. Build foundation and access: TS-010 to TS-014.
3. Build project and source intake: TS-020 to TS-023.
4. Build analysis and palette: TS-030 to TS-035.
5. Build separation and preview: TS-040 to TS-043.
6. Build editor operations: TS-050 to TS-057.
7. Build preflight: TS-060 to TS-062.
8. Build export and manifests: TS-070 to TS-074.
9. Complete save/history: TS-080 to TS-081.
10. Complete security, reliability and pilot QA: TS-090 to TS-104.
11. Proceed to R2/R3 only after the first real customer workflow and export are accepted.

## 5. MVP Epic Checklist

- [ ] TS-E01 — Discovery and production feasibility
- [ ] TS-E02 — Application foundation and workspace access
- [ ] TS-E03 — Projects, jobs and source artwork
- [ ] TS-E04 — Colour analysis and palette
- [ ] TS-E05 — Separation generation and preview
- [ ] TS-E06 — Separation editor
- [ ] TS-E07 — Preflight and quality validation
- [ ] TS-E08 — Export and production handoff
- [ ] TS-E09 — Projects, revisions and history (basic MVP)
- [ ] TS-E10 — Security, tenant isolation and audit
- [ ] TS-E11 — Reliability, performance and QA

## 6. Explicitly Deferred / Not MVP Tickets

Do not schedule these as MVP work unless discovery changes the scope:

- Layered PSD and multichannel PSD export (separate validated exporters).
- Factory-specific production positives.
- Unvalidated trapping, underbase/base, polarity, halftone or registration settings.
- Automatic production certification.
- General-purpose AI image generation.
- Automatic reconstruction of photographic artwork.
- Advanced AI object segmentation as the default separation engine.
- Full on-premises deployment or large microservices architecture.

---

**Backlog note:** Ticket dependencies and priorities are a proposed implementation breakdown of the source requirements. Final estimates, sprint assignment and ownership should be added after the discovery exit criteria and API contracts are confirmed.
