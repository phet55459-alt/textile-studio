# TEXTILE STUDIO
## Frontend Specification Document

**Document version:** 1.0  
**Status:** Proposed frontend implementation specification  
**Product:** Textile Studio (provisional name)  
**Product type:** B2B SaaS — Industrial Textile Artwork Preparation  
**Source documents reviewed:**  
- Textile Studio Master Product Requirements & Technical Project Blueprint, Version 1.0, 25 November 2026
- Textile Studio PRD v1.0
- Textile Studio Technical Architecture Document v1.0
- Textile Studio Security and Access Control Document v1.0

---

## 1. Purpose

This document defines the frontend scope, page structure, user journeys, interaction behavior, visual workspace, reusable components, client-side state, API integration, accessibility, and frontend acceptance criteria for Textile Studio.

Textile Studio helps textile designers and prepress teams prepare artwork for fabric printing. The frontend must make colour analysis, colour separation, manual correction, preflight, review, revision tracking, and export understandable and controllable.

**Core product principle:** Automate repetitive artwork preparation; keep production-critical decisions visible, editable and reviewable.

The frontend is an operator workspace, not a general-purpose AI image generator. It must not suggest that a file is production-certified or machine-ready unless a specific customer workflow has been validated.

## 2. Frontend Goals

1. Provide a clear path from new job to saved, checked, exported artwork.
2. Keep the original source artwork visibly distinct from derived working artwork.
3. Make exact colour extraction and palette reduction/quantization distinct choices.
4. Make composite and individual plate inspection fast and predictable.
5. Provide usable editing tools without compromising plate alignment.
6. Show processing, saving, preflight, approval and export states clearly.
7. Preserve traceability across jobs, revisions, approvals and exports.
8. Display permissions in the UI while relying on backend authorization for enforcement.
9. Keep the MVP focused on the first validated separation workflow.
10. Support confidential customer artwork with private-by-default UI and download behavior.

## 3. Scope and Release Boundaries

### 3.1 MVP / P0 frontend scope

- Authentication and organization/workspace selection.
- Dashboard and project/job list.
- Create job and upload artwork.
- Artwork metadata and image-property inspection.
- Colour analysis and palette selection.
- Exact extraction and user-selected palette reduction.
- Generate aligned colour masks/plates.
- Composite preview and individual plate preview.
- Plate list, visibility, isolation and plate information.
- Brush, eraser, adjustable brush size, fill, merge, split and recolour.
- Rename plates.
- Zoom, pan, fit-to-screen, undo and redo.
- Basic preflight results with warnings and blocking errors.
- PNG/TIFF export, ZIP package and manifest.
- Project saving, revision records and history.
- Responsive application shell and clear error/empty/loading states.

### 3.2 Planned later releases (do not present as MVP-ready)

**P1 / Release 2**
- Validated spot-channel workflow.
- Factory/machine profiles.
- Repeat inspection.
- Team review and approvals, beyond the basic revision/approval status needed for pilot.
- Batch processing.
- Production-specific channel order and controls.

**P2 / Release 3**
- Colourways and palette libraries.
- Advanced colour management and colour matching.
- Motif/object extraction and vectorization.
- AI-assisted cleanup and AI design generation.
- Repeat design tools, automation, integrations and enterprise deployment.

### 3.3 Explicitly out of scope for MVP

- General-purpose AI image generation.
- Automatic reconstruction of photographic artwork.
- Advanced AI segmentation as the default separation engine.
- Unvalidated rotary-screen or machine-specific exports.
- Unvalidated trapping, underbase, polarity, positive/negative or registration defaults.
- Automatic production certification.
- Generic machine-ready production positives without confirmed specifications.
- Full enterprise or on-premises deployment.
- Large microservices-specific frontend assumptions.

The UI may show future capabilities as disabled/“Planned” only if product design chooses to expose the roadmap. Do not include nonfunctional controls that look available.

## 4. Users and Permission-Aware Experience

The application uses organization membership and role-based access. Roles are assigned per organization, not globally.

| Role | Frontend experience |
|---|---|
| Owner/Admin | Workspace dashboard, projects, member/role management, organization settings, audit history and organization-level resources. |
| Designer | Create jobs, upload artwork, analyze colours, generate separations, edit, save revisions and submit work when allowed. |
| Prepress Operator | Inspect/correct plates, run preflight and prepare exports. |
| Reviewer/Approver | View permitted projects/revisions, add review notes, approve or reject permitted revisions. |
| Viewer | View permitted projects, previews, status and approved outputs; no editing controls. |

### Permission UX rules

- Hide or disable actions the current role cannot perform, with a concise explanation when helpful.
- Treat UI permission checks as presentation only; the backend must enforce every protected operation.
- Do not allow users to change their own role in the frontend.
- Show the active organization clearly when a user belongs to multiple organizations.
- On membership removal or session invalidation, clear protected client state and return to an appropriate access/login screen.
- Approval must target a specific revision. Avoid implying that approval guarantees physical print quality.
- Prevent self-approval by default in the UI where the customer policy disallows it; final enforcement belongs to the backend.

## 5. Information Architecture

### 5.1 Primary navigation

Recommended authenticated application shell:

- **Dashboard**
- **Projects / Jobs**
- **Workspace settings** (role-gated)
- User menu: profile, active organization, account/session actions, logout

The editor should use a focused workspace shell with a back-to-job/project link and job-specific navigation rather than the full dashboard navigation.

### 5.2 Route map

Suggested Next.js route structure:

```text
/(auth)
  /login
  /register                    # include only if account self-registration is enabled
  /accept-invitation           # if invitation flow is enabled

/app
  /dashboard
  /projects
  /projects/new
  /projects/[projectId]
  /jobs/new                    # create job within project or workspace
  /jobs/[jobId]
  /jobs/[jobId]/workspace
  /jobs/[jobId]/preflight
  /jobs/[jobId]/export
  /jobs/[jobId]/history
  /jobs/[jobId]/review          # role/policy gated
  /settings
  /settings/members             # Owner/Admin
  /settings/organization        # Owner/Admin
  /settings/audit               # Owner/Admin
```

Route names are a frontend proposal. Align final paths with backend resource design before implementation.

## 6. Global Application Shell

### 6.1 Header

Show:
- Textile Studio product mark/name.
- Current organization/workspace selector when multiple organizations are supported.
- Current page or breadcrumb.
- User avatar/name or account menu.
- Session/account actions.

Do not show confidential artwork thumbnails in global navigation unless they are intentionally part of the current workspace context.

### 6.2 Sidebar

- Dashboard
- Projects
- Settings (permission-gated)

Sidebar must support collapsed/expanded states on desktop and a drawer on smaller screens.

### 6.3 Global status and notifications

Use non-blocking notifications for:
- Upload completed/failed.
- Analysis or separation completed/failed.
- Save completed/failed.
- Preflight completed.
- Export ready/failed.
- Access/session errors.

Use blocking confirmation dialogs for destructive or irreversible actions, such as deleting a job, removing a plate, or discarding unsaved edits.

### 6.4 Global UI states

Every data-driven page must account for:
- Initial loading / skeleton.
- Empty state.
- Loaded state.
- Partial loading.
- Error with retry where appropriate.
- Permission denied.
- Session expired.
- Offline/network interruption where detectable.
- Processing or queued state.

## 7. Screen Specifications

## 7.1 Login / Authentication

**Purpose:** Authenticate a user before access to private workspace resources.

Elements:
- Email/username field according to chosen authentication provider.
- Password field if password login is selected.
- Submit/login action.
- Account recovery link if supported.
- Invitation acceptance entry point when applicable.
- Safe error message.

Behavior:
- Prevent duplicate submission while request is pending.
- Use generic public errors that do not reveal whether an email is registered.
- Do not store long-lived secrets in local storage.
- Respect secure session strategy chosen by backend.
- Redirect to organization selection if needed, otherwise dashboard.
- Logout must invalidate the session and clear protected client data.

Authentication provider, MFA requirement, session lifetime and exact account flows remain open decisions.

## 7.2 Organization / Workspace Selection

Show organizations the authenticated user belongs to:
- Organization name.
- Optional logo/avatar.
- Membership role.
- Select/open workspace action.

If the user belongs to one organization, the app may select it automatically, provided the active context remains clear.

The frontend must never treat an organization ID supplied by the browser as authorization proof.

## 7.3 Dashboard

**Purpose:** Give the user a useful entry point to current work.

Suggested content:
- Welcome and active organization.
- “New job” primary action.
- Recent projects/jobs.
- Job status summary.
- Recently edited jobs.
- Items awaiting review, only if review workflow is enabled and the user has access.
- Recent activity summary, where available.

Job statuses from the PRD:
`Draft → Processing → Needs Review → Approved → Exported → Archived`

Display status labels consistently. If backend states include additional internal values, map them to safe user-facing labels without losing the underlying status.

Dashboard must not claim numerical time savings or accuracy guarantees.

## 7.4 Projects / Jobs List

Features:
- List or table of permitted projects/jobs.
- Search by project name or customer reference.
- Filter by status where status data is available.
- Sort by updated/created date.
- Create new project/job.
- Open project/job.
- Display project name, job name/reference, status, latest revision, updated date and owner/creator where available.

Requirements:
- Paginate large lists.
- Show empty state with a create action.
- Show no-results state for filters.
- Never expose another organization’s project through client-side ID manipulation.

## 7.5 Create Project / New Job

Fields:
- Project name or customer reference.
- Job name.
- Optional description or notes only if supported by the API.
- Workflow selection when available and confirmed:
  - Colour layers (MVP generic aligned masks)
  - Spot channels (future/validated workflow)
  - Validated production profile (future)

Do not ask for unconfirmed machine settings as mandatory MVP fields. Machine, print process, screen count, physical dimensions, DPI, trapping, underbase, polarity and repeat requirements are customer/workflow decisions.

After creation, navigate to upload/intake for the new job.

## 7.6 Artwork Upload and Inspection

**Purpose:** Accept PNG/JPEG artwork and show reliable source metadata.

### Upload area
- Drag-and-drop zone.
- File picker.
- Supported format note: PNG and JPEG/JPG for initial prototype.
- Configured maximum file size and image dimensions, when provided by backend.
- Upload progress and cancel action if supported.
- Clear invalid/corrupt/unsupported file feedback.

### Metadata panel
Display available values:
- Original filename.
- File size.
- Width and height in pixels.
- Total pixel count.
- Colour mode.
- Transparency/alpha presence.
- Resolution/DPI metadata when present.
- Source checksum or shortened identifier if product chooses to expose it.

### UX rules
- Make clear that the original file is preserved as an immutable source.
- Show preview without implying the source has been modified.
- Do not silently colour-correct, normalize or quantize the source.
- Warn when source resolution may be insufficient for a requested physical output size, but only when dimensions/DPI requirements are known.
- Keep physical width/height and target DPI optional until a validated workflow requires them.
- Display upload and inspection status separately when the backend exposes separate stages.

## 7.7 Colour Analysis and Palette Selection

**Purpose:** Review extracted colours before generating plates.

### Analysis mode choice
Provide two distinct options:
1. **Exact colour extraction** — preserve exact source colour values; appropriate for indexed/flat-colour artwork.
2. **Palette reduction / quantization** — reduce artwork to a user-selected palette size and may change pixels.

The UI must clearly explain that quantization can alter appearance and requires user selection/review. Never silently switch modes.

### Palette panel
For each palette entry display:
- Swatch.
- Palette entry ID.
- Editable display name.
- HEX and RGB values.
- Pixel count.
- Coverage percentage.
- Selected/locked state.
- Exact or quantized origin where available.

Actions:
- Select/deselect colour for separation.
- Rename.
- Merge selected entries.
- Lock/unlock selected colours during optimization.
- Set palette size for reduction.
- Manual palette entry/import only if supported in the MVP implementation.

### Analysis controls
- Start/re-run analysis.
- Choose analysis mode.
- Configure palette size only for reduction.
- Confirm palette and proceed to separation generation.

### States
- Not analyzed.
- Analysis queued/running.
- Analysis complete.
- Analysis failed.
- Palette edited/unsaved.
- No valid colours / unsupported artwork.

Show processing progress when available. Long-running work must not freeze the page.

## 7.8 Separation Workspace (Primary Frontend Screen)

The workspace is the central operator experience.

### Layout

Use the architecture’s three-column workspace:

```text
┌──────────────────────────────────────────────────────────────────────┐
│ Job name | Revision | Save status | Preflight | Export             │
├─────────────────┬────────────────────────────────┬───────────────────┤
│ Left panel      │ Main canvas                   │ Right panel       │
│                 │                                │                   │
│ Tools           │ Composite / Plate preview     │ Plate information │
│ Plate list      │ Zoom / Pan / Selection        │ Colour data       │
│ Visibility      │                                │ Tool options      │
│                 │                                │ History           │
├─────────────────┴────────────────────────────────┴───────────────────┤
│ Dimensions | Zoom | Active plate | Processing / selection status    │
└──────────────────────────────────────────────────────────────────────┘
```

### Top toolbar
- Back to project/job.
- Job name.
- Revision identifier.
- Save status: Saved / Unsaved changes / Saving / Save failed.
- Undo.
- Redo.
- Composite/plate view switch.
- Preflight.
- Export.

Keep production-critical settings visible. Do not hide critical workflow choices in obscure menus.

### Left panel: tools and plate list

Tool groups:
- Select/region selection.
- Brush.
- Eraser.
- Fill.
- Pan/hand.
- Zoom controls.

Plate list item:
- Visibility toggle.
- Swatch/colour.
- Plate name.
- Optional plate ID.
- Selection/active indicator.
- Optional warning indicator.
- Context actions: rename, merge, split, recolour, remove from selected separation set (confirm before destructive operation).

Plate visibility and active plate are separate states:
- Visibility controls whether the plate contributes to composite.
- Active plate identifies the target for editing and inspection.

### Main canvas
Modes:
- Composite view: reconstruct artwork from selected visible plates.
- Individual plate view: inspect one plate independently.

Canvas capabilities:
- Zoom.
- Pan.
- Fit to screen.
- Pixel-level inspection.
- Selection overlay.
- Checkerboard or configurable background for transparent areas.
- Display source/canvas dimensions.
- Do not independently resize or shift plates.

The canvas should preserve the same coordinate system and origin for all plates. The frontend must not apply plate-specific transforms that could imply or cause misalignment.

### Right panel: context-sensitive inspector
Tabs or sections:
- Plate information.
- Colour data.
- Tool options.
- History.

Plate information:
- Plate name and ID.
- Associated palette entry.
- Colour HEX/RGB where applicable.
- Canvas dimensions.
- Visibility.
- Revision/source linkage when available.

Tool options:
- Brush size.
- Fill/region settings supported by engine.
- Active operation settings.
- Do not invent production parameters such as trapping or underbase.

History:
- Recent edit operations.
- Undo/redo availability.
- Save/revision state.
- History entries should be descriptive, e.g. “Brush edit on Blue plate,” without exposing internal filesystem paths.

### Bottom status bar
Show:
- Canvas width × height.
- Current zoom percentage.
- Active plate.
- Current tool.
- Processing or saving state.
- Selection/region status where relevant.

### Workspace interactions
- Clicking a plate selects it.
- Visibility toggle changes composite visibility without changing active edit target.
- Isolate plate switches to individual plate view.
- Composite view is reconstructable from plate data and palette metadata.
- Changes appear in preview after the backend/engine confirms the edit.
- For expensive operations, show pending state and avoid blocking unrelated navigation.
- Warn before navigating away with unsaved edits; use backend save state as authoritative.

## 7.9 Editing Tools

Required MVP tools:
- Brush/paint pixels onto a plate.
- Eraser/remove pixels from a plate.
- Adjustable brush size.
- Fill a selected region.
- Connected-region selection.
- Merge plates.
- Split a colour into separate plates.
- Recolour/reassign a selected region to another colour.
- Rename plate.
- Visibility toggle.
- Isolate plate.
- Zoom, pan, fit to screen.
- Undo and redo.

### Tool behavior requirements
- Display the active tool clearly.
- Display brush size and other supported options in the inspector.
- Provide cursor feedback where practical.
- Keep all plate dimensions and coordinates aligned.
- Use non-destructive operation history where practical.
- Confirm destructive structural actions (merge, split, remove) when needed.
- Disable tools that cannot operate in the current view/selection state and explain why.
- Do not claim an operation succeeded until the backend/engine confirms it.
- Undo/redo state must reflect the revision operation stack, not merely visual UI history.

Keyboard shortcuts may be introduced after core interactions are stable; they are not a release blocker.

## 7.10 Save and Revision History

The frontend must make save/revision state visible.

Revision list/history should show:
- Revision ID/number.
- Created by.
- Created date/time.
- Summary or operation context if available.
- Status.
- Approval state if enabled.
- Export links associated with that revision.

Rules:
- Original artwork remains immutable.
- Saving creates or updates a working revision according to backend contract.
- Approved revisions must not be silently overwritten.
- Exports must link to the exact revision used.
- A production-critical setting change must be traceable.
- If editing an approved revision, create a new revision or show that approval is invalidated according to backend policy.

## 7.11 Preflight Report

**Purpose:** Present quality checks before export.

### Initial checks
- Expected canvas dimensions across plates.
- Alignment consistency.
- Origin consistency.
- Unexpected empty plates.
- Unexpected colours.
- Missing palette entries.
- Target DPI and physical dimensions when specified.
- Suspicious tiny isolated regions.
- Potential unintended holes/gaps where feasible.

### Result classification
- **Blocking error:** prevents export.
- **Warning:** requires attention but may not prevent export.

### UI
- Summary counts for errors and warnings.
- Grouped results by category.
- Plate-specific warning links that focus/select the relevant plate when possible.
- Details and recommended operator action.
- Generate/report association with the current revision.
- Re-run preflight action.

The frontend must not label the report as certification or guarantee print quality.

## 7.12 Export and Download

### Export options (MVP)
- Individual PNG plates.
- Individual TIFF plates.
- ZIP package containing plate files.
- Composite preview.
- JSON manifest.
- CSV manifest.

### Export screen
Show:
- Job/project name.
- Source revision.
- Preflight status.
- Selected output formats.
- Package contents summary.
- Export progress.
- Export status and download action when ready.
- Manifest preview or metadata summary where feasible.

Manifest fields, where applicable:
- Job ID.
- Project name.
- Revision ID.
- Plate name.
- Colour value.
- Canvas dimensions.
- DPI when specified.
- Export timestamp.
- Algorithm version.
- Processing settings.

### Export UX and safety
- Block export when blocking preflight errors exist, unless a documented customer policy explicitly permits override.
- If warnings exist, show them before export and require acknowledgement where product policy requires.
- Do not call generic PNG/TIFF “machine-ready positives.”
- Require authorization before download.
- Use expiring signed links where appropriate; never expose raw storage paths.
- Display download link expiry only if backend provides it.
- Record export/download events through backend audit functionality.
- Keep source artwork and generated export private by default.

## 7.13 Review and Approval (basic pilot / planned collaboration)

Review workflow:
`Draft revision → Submit for review → Needs Review → Approved OR Changes Requested → New revision`

UI:
- Submit revision action for authorized roles.
- Reviewer view of exact submitted revision.
- Review notes.
- Approve/reject actions for Reviewer/Approver only.
- Decision, reviewer identity and timestamp.
- Changes-requested state with notes.
- Revision history and approved revision marker.

Rules:
- Approval is revision-specific.
- A later edit must create a new revision or invalidate approval according to policy.
- Prevent self-approval by default where configured.
- Do not imply that approval certifies physical print quality.

## 7.14 Organization Settings and Members

Owner/Admin-only screens, subject to MVP inclusion:
- Organization profile/settings.
- Member list.
- Invite member.
- Remove member.
- Change member role.
- Audit history.

The frontend must:
- Show current role and invitation/member status.
- Confirm removal and role changes.
- Make role-change impact clear.
- Avoid allowing a user to grant themselves a higher role.
- Refresh or invalidate affected access state after membership changes.

Exact invitation flow and whether multi-organization membership is supported remain implementation decisions.

## 8. Visual Design and Interaction Principles

The source documents do not prescribe a final brand palette or visual theme. Use a restrained, professional B2B production-software visual language; confirm brand tokens separately.

Recommended principles:
- High information clarity over decorative effects.
- Strong contrast for canvas, plate list and inspector.
- Clear active/selected/disabled states.
- Distinct status colours for success, warning and blocking error, paired with text/icons (not colour alone).
- Consistent spacing and typography.
- Keep artwork canvas as the dominant workspace region.
- Avoid excessive cards, gradients, glass effects or animation that reduce precision.
- Make dense technical metadata readable and scannable.
- Use confirmation dialogs for destructive changes.
- Use progress indicators for queued/running tasks.
- Provide contextual warnings near the affected job/plate.

## 9. Responsive Behavior

The primary editor is desktop-first because it requires precise artwork manipulation.

### Desktop / large viewport
- Full three-column editor.
- Resizable or collapsible side panels where feasible.
- Canvas receives remaining width.
- Persistent top toolbar and bottom status bar.

### Tablet
- Allow left/right panels to collapse into drawers or tabs.
- Keep canvas controls accessible.
- Preserve composite/plate switch and active plate information.

### Mobile
- Prioritize project/job browsing, status, preview and review.
- Editing may be limited; do not promise full precision editing unless tested.
- Use stacked panels/drawers.
- Keep upload and basic inspection usable where supported.

No fixed breakpoint values are specified by source documents; define them during UI implementation and validate against actual canvas behavior.

## 10. Frontend Architecture

### 10.1 Recommended stack from TAD
- Next.js + React + TypeScript.
- Tailwind CSS.
- Konva.js for canvas rendering/editing (or Fabric.js after a short technical comparison).
- REST API client for `/api/v1`.
- Playwright for browser end-to-end tests.

### 10.2 Suggested feature structure

```text
apps/web/
  app/
    (auth)/
    dashboard/
    projects/
    jobs/
      [jobId]/
        workspace/
        preflight/
        export/
        history/
        review/
    settings/
  components/
    layout/
    common/
    upload/
    canvas/
    dialogs/
    feedback/
  features/
    authentication/
    organizations/
    dashboard/
    projects/
    artwork-upload/
    palette/
    separation/
    editor/
    preflight/
    export/
    revisions/
    review/
    settings/
  hooks/
  services/
    api-client.ts
    upload-service.ts
    processing-service.ts
    revision-service.ts
    export-service.ts
  state/
  types/
```

### 10.3 Frontend responsibility boundary
The frontend:
- Maintains session and active organization context.
- Displays project/job data.
- Sends user operations to the backend.
- Renders returned previews and plate assets.
- Displays processing progress, errors and status.
- Maintains interaction state (tool, selected plate, zoom, panels).
- Does not implement authoritative colour extraction, mask generation, preflight or export algorithms.

## 11. Client State Model

Separate state into categories.

### Server state
- User/session profile.
- Organizations and membership.
- Projects/jobs.
- Artwork metadata.
- Analysis runs and palette results.
- Separation sets and plates.
- Revisions and operation history.
- Preflight reports.
- Exports and download status.
- Review/approval records.

Use API responses as the source of truth. Cache and invalidate carefully after mutations.

### Editor interaction state
- Active job/revision.
- View mode: composite or plate.
- Active plate ID.
- Visible plate IDs.
- Active tool.
- Brush size.
- Current selection/region.
- Zoom and pan.
- Panel open/collapsed state.
- Pending operation state.
- Undo/redo availability.

### Unsaved state
- Pending edit operations.
- Palette changes not yet committed.
- Revision save state.
- Export configuration state.

Do not confuse local canvas interaction state with persisted revision state.

## 12. API Integration Requirements

Use versioned REST endpoints under `/api/v1` as proposed by the TAD. Frontend must use stable IDs and structured errors.

Expected endpoint groups include:

```text
Auth/workspace:
POST   /api/v1/auth/login
POST   /api/v1/auth/logout
GET    /api/v1/me
GET    /api/v1/organizations
GET    /api/v1/organizations/{organization_id}/members

Projects/jobs:
POST   /api/v1/projects
GET    /api/v1/projects
GET    /api/v1/projects/{project_id}
PATCH  /api/v1/projects/{project_id}
POST   /api/v1/projects/{project_id}/jobs
GET    /api/v1/jobs/{job_id}
PATCH  /api/v1/jobs/{job_id}

Artwork:
POST   /api/v1/jobs/{job_id}/artwork
GET    /api/v1/artworks/{artwork_id}
GET    /api/v1/artworks/{artwork_id}/metadata

Processing:
POST   /api/v1/jobs/{job_id}/analysis
GET    /api/v1/processing-runs/{run_id}
POST   /api/v1/processing-runs/{run_id}/separations
GET    /api/v1/separation-sets/{separation_set_id}
GET    /api/v1/separation-sets/{separation_set_id}/plates

Editing/revisions:
POST   /api/v1/revisions
GET    /api/v1/revisions/{revision_id}
POST   /api/v1/revisions/{revision_id}/operations
POST   /api/v1/revisions/{revision_id}/undo
POST   /api/v1/revisions/{revision_id}/redo

Preflight/export:
POST   /api/v1/revisions/{revision_id}/preflight
GET    /api/v1/preflight-reports/{report_id}
POST   /api/v1/revisions/{revision_id}/exports
GET    /api/v1/exports/{export_id}
GET    /api/v1/exports/{export_id}/download
```

These endpoints are architecture proposals and must be reconciled with the final API specification.

### API UX rules
- Long-running operations return run/job IDs; poll status initially.
- Use stable error codes and safe user-facing messages.
- Paginate lists.
- Use idempotency protection for retryable create/export requests where supported.
- Do not expose storage paths or credentials.
- Handle expired sessions and authorization failures globally.
- The frontend must never assume that hiding a control replaces backend authorization.

## 13. Security and Privacy Requirements for Frontend

- Artwork, palettes, plates, previews, production settings and exports are confidential.
- Keep customer artwork private by default.
- Do not use public image URLs for private artwork.
- Do not put artwork content or sensitive filenames in public URLs.
- Do not store long-lived secrets in local storage.
- Use the selected secure session mechanism; HTTP-only secure cookies are recommended where applicable.
- Protect state-changing cookie-authenticated requests against CSRF.
- Clear protected caches on logout, organization switch or access revocation.
- Avoid logging artwork, file contents, credentials or signed download URLs.
- Show downloads only after backend authorization.
- Use expiring signed links where appropriate.
- Display AI training consent only as an explicit, informed organization-level opt-in if that feature is implemented; uploading artwork must never imply consent.
- Frontend consent controls must not claim training is enabled/disabled unless backed by server state.

## 14. Accessibility and Usability

- Keyboard focus must be visible.
- Inputs must have labels and validation messages.
- Dialogs must trap focus and return focus when closed.
- Status messages must be announced accessibly where practical.
- Do not use colour alone to communicate plate selection, warnings or approval status.
- Provide tooltips or labels for icon-only editor controls.
- Ensure zoom/pan controls are reachable without pointer-only interaction where feasible.
- Support reduced motion for nonessential animation.
- Canvas accessibility is limited; provide adjacent plate lists, metadata and action controls as accessible DOM elements.

## 15. Error and Empty-State Copy Guidelines

Use concise, actionable language.

Examples:
- “This file format isn’t supported. Upload a PNG or JPEG.”
- “The artwork could not be read. Check the file and try again.”
- “Colour analysis failed. Your original artwork is unchanged.”
- “This plate could not be updated. Retry the operation.”
- “Export is blocked by preflight errors. Review the listed issues.”
- “You don’t have permission to perform this action.”
- “Your session has expired. Sign in again.”

Do not show raw stack traces, server filesystem paths, object-storage keys, secret values or internal worker errors.

## 16. Frontend Testing Requirements

### Unit/component tests
- Palette selection and locked-colour state.
- Plate visibility vs active plate behavior.
- Tool selection and brush-size controls.
- Save-state indicators.
- Permission-based action rendering.
- Preflight warning/error presentation.
- Export status mapping.

### Integration tests
- Upload metadata display.
- Analysis → palette → separation workflow.
- Plate selection and preview switching.
- Edit operation submission and response handling.
- Undo/redo state synchronization.
- Save revision and history refresh.
- Preflight and export request flow.
- Role-aware screens and organization switching.

### End-to-end tests (Playwright)
- Login and workspace entry.
- Create project/job and upload supported artwork.
- Reject invalid/corrupt/unsupported upload.
- Analyze colours and select palette.
- Generate plates and verify composite/individual view.
- Perform brush/erase/merge/split/recolour/fill operations.
- Confirm undo/redo restores expected state.
- Run preflight and display warnings/blocking errors.
- Export PNG/TIFF and ZIP/manifest.
- Reopen project and inspect saved revision.
- Verify Viewer cannot edit.
- Verify Designer cannot manage members.
- Verify Reviewer/Approver can approve only permitted revisions.
- Verify cross-tenant resource IDs do not expose other organizations’ data.

## 17. Frontend Acceptance Criteria

The frontend is ready for the MVP pilot when:

1. A user can authenticate and enter the correct organization workspace.
2. A project/job can be created and reopened.
3. PNG/JPEG artwork uploads with progress and safe error handling.
4. Source metadata is displayed correctly and the original remains unchanged.
5. Exact extraction and quantization are clearly distinguished.
6. Palette entries show swatches, HEX/RGB and coverage data when returned.
7. Selected palette entries can be used to generate plates.
8. Composite and individual plate views are available.
9. Plate visibility and active editing target are distinct and predictable.
10. Required editing controls work and reflect confirmed engine results.
11. Undo/redo matches the persisted operation history.
12. All plates remain aligned and share canvas dimensions.
13. Preflight separates warnings from blocking errors.
14. Export supports the agreed PNG/TIFF outputs, ZIP package and manifest.
15. Export is linked to the exact revision.
16. Save status and revision history are visible.
17. UI actions respect role permissions and backend failures.
18. Artwork and exports remain private and are downloaded only through authorized flows.
19. Loading, empty, error, permission and processing states are designed.
20. Customer artwork is not used for AI training without explicit authorized opt-in.

Final pilot acceptance requires testing against representative customer artwork and checking exported files in the customer’s actual downstream software.

## 18. Open Frontend Decisions

These are not settled by the source documents:

- Final brand identity, typography and colour tokens.
- Final authentication provider and login method.
- Whether self-registration is enabled or access is invitation-only.
- Whether multi-organization membership is supported in the first release.
- Final responsive breakpoints and mobile editing scope.
- Konva.js vs Fabric.js (TAD recommends a short technical comparison).
- Exact canvas rendering strategy for large images and masks.
- Upload limits and maximum supported image dimensions.
- Exact save/autosave model and operation batching.
- Exact status values and error-code contract.
- Final permission scopes and project assignment rules.
- Approval/self-approval policy.
- Whether review/approval is in the pilot MVP or later production release.
- Exact first export contract and downstream software compatibility.
- Which preflight checks are blocking vs warning.
- Retention, deletion, backup and recovery policy UI.
- Whether AI consent controls are required in the first release.

Do not resolve these decisions by silently inventing customer or production requirements.

## 19. Implementation Sequence

1. Confirm discovery outcomes and first customer workflow.
2. Build application shell, authentication and organization context.
3. Build dashboard, projects and job creation.
4. Build upload/intake and metadata inspection.
5. Build colour analysis and palette review.
6. Build separation generation and preview rendering.
7. Build editor shell, plate list and canvas navigation.
8. Implement editing operations and operation history.
9. Build preflight report.
10. Build export configuration, progress and download.
11. Build revision history and basic review/approval as agreed.
12. Add role-aware settings and audit UI where in MVP.
13. Complete accessibility, security and end-to-end tests.
14. Validate with real customer artwork and downstream software.

---

**Document note:** This specification translates the supplied product, architecture and security documents into frontend requirements. It preserves open customer/process decisions and does not claim that proposed features, permissions or production workflows are already validated.
