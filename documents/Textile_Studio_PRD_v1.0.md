# TEXTILE STUDIO

## Product Requirements Document (PRD)

**Version:** 1.0\
**Document status:** Initial product requirements\
**Product category:** B2B SaaS -- Textile Artwork Preparation\
**Target users:** Textile designers, prepress operators, production
managers\
**Initial market:** Textile manufacturers, fabric printers and
print-preparation studios\
**Product name:** Textile Studio (provisional)

------------------------------------------------------------------------

## 1. Product Overview

Textile Studio is a web-based platform designed to simplify and automate
textile artwork preparation, particularly colour separation.

The software allows users to upload textile artwork, analyse its
colours, generate individual colour masks or plates, manually correct
those separations, inspect the complete design and export the resulting
files.

The central objective is to reduce repetitive manual artwork preparation
while preserving the designer's control over production-critical
decisions.

### Product vision

Become a reliable digital workspace where textile artwork can be
converted into editable, reviewable and validated colour separations.

### Product mission

Reduce manual tracing, improve consistency, make corrections easier and
help textile production teams prepare artwork more efficiently.

### Core product principle

**Automate repetitive work. Keep important production decisions visible,
editable and reviewable.**

------------------------------------------------------------------------

## 2. Problem Statement

Textile designers and prepress operators often spend considerable time
manually preparing artwork for printing.

Common problems include:

-   Manually tracing individual colour regions.
-   Creating separate layers or plates for each colour.
-   Repeating similar work across multiple designs.
-   Missing small regions or creating unwanted gaps.
-   Inconsistent edges and overlapping regions.
-   Reworking artwork before it can be used in downstream production
    software.
-   Difficulty tracking changes between revisions.

An approved artwork design is not necessarily ready for printing. It may
still require colour separation, correction, validation and export.

### Proposed solution

Textile Studio will automate the initial colour-analysis and separation
process and provide operators with tools to inspect and correct the
generated result.

------------------------------------------------------------------------

## 3. Product Goals

### Primary goals

1.  Allow users to upload textile artwork.
2.  Automatically identify colours in the artwork.
3.  Generate a separate editable mask or plate for each selected colour.
4.  Maintain exact alignment between all generated plates.
5.  Provide manual editing and correction tools.
6.  Show a composite preview of the separated artwork.
7.  Validate basic separation quality before export.
8.  Export individual plates and a complete export package.
9.  Save projects and maintain revision history.

### Success indicators

The product should be evaluated using:

-   Reduction in artwork preparation time.
-   Reduction in manual correction time.
-   Accuracy compared with customer-approved reference separations.
-   Correct alignment between generated plates.
-   Successful opening of exported files in the customer's downstream
    software.
-   Operator satisfaction and repeated usage.

No numerical accuracy or time-saving guarantee is assumed until it has
been measured using real customer artwork.

------------------------------------------------------------------------

## 4. Target Users and Personas

### 4.1 Textile Designer

**Responsibilities:** Creates or receives artwork and prepares it for
textile printing.

**Needs:** - Upload artwork. - Analyse colours. - Generate colour
separations. - Correct individual regions. - Save multiple versions.

**Expected benefit:** Less repetitive tracing and more time for creative
work.

### 4.2 Prepress Operator

**Responsibilities:** Prepares artwork for the printing process.

**Needs:** - Inspect individual plates. - Rename, merge and split
colours. - Correct missing or unwanted regions. - Check alignment. - Run
preflight checks. - Export files.

**Expected benefit:** More consistent preparation and less correction
work.

### 4.3 Production Manager

**Responsibilities:** Reviews and approves production artwork.

**Needs:** - Inspect final artwork. - Compare revisions. - Review
warnings. - Approve or reject jobs. - Track job history.

**Expected benefit:** Better visibility and accountability.

### 4.4 Administrator

**Responsibilities:** Manages users and workspace operations.

**Needs:** - Manage users and roles. - Manage projects and storage. -
Control access. - Review activity records. - Manage production profiles
when available.

**Expected benefit:** Controlled access and predictable operations.

------------------------------------------------------------------------

## 5. Product Scope and Release Strategy

The product will be developed in stages to avoid building advanced
features before the core separation workflow is proven.

### Release 0 --- Discovery and feasibility

Purpose: Understand the actual customer production workflow.

Activities: - Identify the printing process. - Identify the target
machine and downstream software. - Collect source artwork and approved
separated outputs. - Understand colour separation rules. - Confirm
accepted export formats. - Define the first customer test workflow.

**Exit condition:** A documented workflow, representative sample set and
initial technical production requirements.

### Release 1 --- Initial MVP

This is the first major development target.

Included: - Artwork upload. - File information and metadata. - Colour
analysis. - Palette selection. - Colour mask generation. - Composite
preview. - Individual plate preview. - Manual editing tools. - Basic
preflight checks. - PNG/TIFF export. - ZIP export package and
manifest. - Project saving and revision tracking.

### Release 2 --- Production workflow

Planned: - Factory and machine profiles. - Validated spot-channel
workflow. - Screen or ink ordering. - Repeat inspection. - Batch
processing. - Team review and approval. - Advanced colour management. -
Production-specific controls.

### Release 3 --- Advanced textile platform

Planned: - Colourways and palette libraries. - Motif/object
extraction. - Vectorization. - Artwork cleanup assistance. - Repeat
design tools. - Pattern variations. - Workflow automation and
integrations. - Enterprise deployment options.

------------------------------------------------------------------------

## 6. Core User Workflow

The expected workflow is:

1.  User logs in and opens the workspace.
2.  User creates a new production job.
3.  User uploads textile artwork.
4.  System displays file information and image properties.
5.  User selects or confirms a separation workflow.
6.  System analyses the artwork colours.
7.  User reviews and adjusts the suggested palette.
8.  System generates individual colour masks or plates.
9.  User inspects the composite preview.
10. User opens individual plates for inspection.
11. User corrects the artwork using editing tools.
12. User runs preflight checks.
13. User saves a revision.
14. User submits the job for approval when required.
15. User exports the approved files.
16. User can reopen the project later.

------------------------------------------------------------------------

## 7. Functional Requirements

### 7.1 User Authentication and Workspace

The application should support user accounts and organization-based
workspaces.

Requirements: - User registration and login. - Secure authentication. -
Organization/workspace association. - Project ownership. - Role-based
permissions as the team workflow is introduced.

Proposed roles: - Owner/Admin - Designer - Prepress Operator -
Reviewer/Approver - Viewer

### 7.2 Project Management

Users should be able to:

-   Create a project.
-   Enter a project name or customer reference.
-   Upload source artwork.
-   Save project settings.
-   Reopen existing projects.
-   View project status.
-   Create revisions.
-   View previous revisions.
-   Track approval and export history.

Suggested project statuses:

`Draft → Processing → Needs Review → Approved → Exported → Archived`

### 7.3 Artwork Upload and Inspection

**Initial supported formats:** - PNG - JPEG/JPG

Requirements: - Upload artwork through the web interface. - Validate
file type and file integrity. - Display original filename. - Display
image width and height. - Display total pixel dimensions. - Display file
size. - Display colour mode. - Detect transparency. - Read resolution
metadata when present. - Preserve the original uploaded file. - Create a
source checksum for traceability. - Show upload and processing
progress. - Handle invalid files with clear error messages.

Future format support, subject to validation: - TIFF - PSD

### 7.4 Automatic Colour Analysis

The system should analyse uploaded artwork and identify its colour
information.

Requirements: - Detect unique colours. - Generate a colour palette. -
Display colour swatches. - Display HEX and RGB values. - Display pixel
coverage per colour. - Display percentage coverage. - Allow users to
rename colours. - Allow users to select colours. - Allow users to merge
selected palette entries. - Allow users to lock selected colours during
palette optimization. - Allow manual palette entry or import where
feasible.

**Important distinction:**

The system must distinguish between:

1.  **Exact colour extraction:** Preserves the original colour values.
2.  **Palette reduction/quantization:** Reduces the number of colours
    and may change artwork pixels.

Palette reduction must be visible and user-controlled. The software must
not silently modify the original artwork.

### 7.5 Colour Separation Engine

This is the central feature of Textile Studio.

The system should generate a separate mask or plate for every selected
colour.

Requirements: - Generate individual colour masks. - Maintain identical
canvas width and height across all plates. - Maintain identical pixel
coordinates and origin. - Preserve alignment between plates. - Link
every plate to its source artwork and project revision. - Support
background and transparency handling. - Allow individual plate
previews. - Generate a composite preview. - Record algorithm version and
processing settings. - Make separation generation reproducible using the
recorded inputs and settings.

Each plate should contain: - Plate ID. - Plate name. - Associated
colour. - Colour HEX/RGB values where applicable. - Canvas dimensions. -
Mask data. - Visibility status. - Creation and revision information.

### 7.6 Separation Editor

Users must be able to correct generated separations manually.

Required tools:

  Tool               Requirement
  ------------------ ---------------------------------------------
  Brush              Paint or add pixels to a plate
  Eraser             Remove unwanted pixels
  Brush size         Adjustable
  Fill               Fill a selected region
  Region selection   Select connected regions
  Merge              Combine two or more plates
  Split              Separate a colour into multiple plates
  Recolour           Reassign selected regions to another colour
  Rename             Change plate names
  Visibility         Show or hide individual plates
  Isolate            Display one plate independently
  Zoom               Magnify artwork
  Pan                Move around the canvas
  Fit to screen      Fit the full artwork in the workspace
  Undo/redo          Reverse or restore editing operations

Additional requirements: - Checkerboard background for transparent
areas. - Non-destructive editing where practical. - Maintain edit
history. - Preserve alignment after edits. - Display clear feedback when
a tool is active.

### 7.7 Composite and Plate Preview

The workspace should provide two main viewing modes.

**Composite view** - Reconstruct the artwork using the selected
plates. - Allow plate visibility toggles. - Help the operator identify
missing or incorrect regions.

**Individual plate view** - Show one selected plate. - Allow zoom and
pixel-level inspection. - Display plate name and colour information. -
Allow the operator to switch between plates quickly.

### 7.8 Preflight and Quality Validation

Before export, the system should inspect the separation outputs.

Checks: - All plates have the expected canvas dimensions. - Plate
alignment is consistent. - Plate origin is consistent. - No unexpected
empty plates. - No unexpected colours. - No missing palette entries. -
Target DPI and physical dimensions when specified. - Suspicious tiny
isolated regions. - Potential unintended holes or gaps where feasible.

Validation results should be classified as:

**Warnings:** Potential issues that require operator attention but do
not necessarily prevent export.

**Blocking errors:** Structural or required-field problems that prevent
the export from being completed.

The system should generate a preflight report associated with the
exported job.

### 7.9 Export System

Initial candidate exports:

-   Individual PNG plates.
-   Individual TIFF plates.
-   ZIP package containing the plate files.
-   Composite preview.
-   JSON manifest.
-   CSV manifest.

The manifest should include, where applicable:

-   Job ID.
-   Project name.
-   Revision ID.
-   Plate name.
-   Colour value.
-   Canvas dimensions.
-   DPI when specified.
-   Export timestamp.
-   Algorithm version.
-   Processing settings.

The system must not label generic PNG/TIFF exports as machine-ready
production positives until the customer's production requirements have
been validated.

**Separate future export requirements:** - Layered PSD. - Multichannel
PSD. - Customer-specific production exports.

These require testing in the actual downstream applications.

### 7.10 Review and Approval

The system should support a review workflow.

Requirements: - Submit a revision for review. - Record reviewer
identity. - Approve or reject a revision. - Add review notes. - Display
approval status. - Preserve the approved revision. - Record
production-critical changes.

Advanced collaboration can be expanded in Release 2.

------------------------------------------------------------------------

## 8. Non-Functional Requirements

### Reliability

-   Failed processing must not corrupt original artwork.
-   Approved revisions must remain unchanged.
-   Processing failures must be logged.
-   Retry handling should be supported for background jobs.

### Performance

-   Display progress for long-running operations.
-   Avoid blocking the user interface during image processing.
-   Benchmark performance using representative artwork.
-   Use background processing for expensive operations.
-   Optimize large-image handling as real workloads are measured.

### Accuracy

-   Compare generated plates with customer-approved reference
    separations.
-   Measure pixel agreement and relevant region differences.
-   Validate alignment.
-   Track operator corrections.
-   Do not claim universal accuracy from a small demo dataset.

### Security and Privacy

-   Private-by-default artwork storage.
-   Organization-level data isolation.
-   Role-based access control.
-   Encrypted network communication.
-   Auditable access and important changes.
-   Clear data retention and deletion rules.
-   No model training using customer artwork without explicit
    permission.

### Maintainability

-   Separate image-processing logic from frontend code.
-   Use modular separation and export engines.
-   Version algorithms and processing settings.
-   Keep production-specific rules configurable.

### Portability

-   Exported files should be usable outside Textile Studio.
-   Avoid unnecessary proprietary file formats.

------------------------------------------------------------------------

## 9. Technical Architecture --- Proposed

The following is the recommended starting architecture, not a
requirement to build every component immediately.

  Layer              Proposed technology
  ------------------ ------------------------------------------------------
  Frontend           Next.js, React, TypeScript
  UI styling         Tailwind CSS
  Canvas editor      Konva.js
  Backend API        Python FastAPI
  Image processing   OpenCV, NumPy, Pillow
  Database           PostgreSQL
  ORM                SQLAlchemy
  Background queue   Redis + Celery
  File storage       Local storage initially; S3-compatible storage later
  Testing            Pytest and Playwright
  Monitoring         Structured logs and error monitoring

### Architecture principles

-   Start with a modular monolith and separate processing workers.
-   Keep deterministic image processing separate from AI functionality.
-   Use conventional image-processing algorithms for exact masks and
    pixel operations.
-   Use export adapters for different output formats.
-   Store source artwork separately from generated outputs.
-   Maintain organization-level data isolation.
-   Version processing algorithms and settings.

### High-level processing flow

Browser interface → Backend API → Project/job record → Original artwork
storage → Processing queue → Image-processing worker → Generated plates
and previews → Editor → Preflight → Export service.

------------------------------------------------------------------------

## 10. MVP Priorities

### P0 --- Required for first usable MVP

1.  Artwork upload and metadata inspection.
2.  Automatic colour analysis.
3.  Palette selection.
4.  Exact colour masks and plate generation.
5.  Composite preview.
6.  Individual plate preview.
7.  Brush and eraser.
8.  Merge and split.
9.  Recolour and fill.
10. Undo and redo.
11. Basic preflight checks.
12. Aligned PNG/TIFF export.
13. ZIP package and manifest.
14. Project saving and revision records.

### P1 --- Next production capabilities

-   Validated spot-channel workflow.
-   Factory profiles.
-   Repeat inspection.
-   Team review and approvals.
-   Batch processing.

### P2 --- Advanced capabilities

-   Colourways and palette libraries.
-   Advanced colour management.
-   Motif extraction.
-   Vectorization.
-   AI-assisted cleanup.
-   AI design generation.
-   Workflow automation.

------------------------------------------------------------------------

## 11. Explicitly Out of Scope for Initial MVP

The initial MVP will not attempt to build:

-   A general-purpose AI image generator.
-   Automatic reconstruction of photographic artwork.
-   Advanced AI-based object segmentation as the default separation
    engine.
-   Unvalidated rotary-screen machine exports.
-   Unvalidated trapping or underbase defaults.
-   Automatic production certification.
-   Generic machine-ready positive/negative generation without confirmed
    specifications.
-   Full enterprise or on-premises deployment.
-   A large microservices architecture.

These exclusions protect the first release from unnecessary complexity
and unverified production assumptions.

------------------------------------------------------------------------

## 12. Quality Assurance and Acceptance Criteria

The MVP will be considered functionally complete when:

### Upload

-   Supported PNG/JPEG files can be uploaded.
-   Invalid files are rejected safely.
-   Original artwork remains preserved.
-   File metadata is displayed correctly.

### Colour analysis

-   Known test images produce expected colour results.
-   Exact extraction is distinguishable from quantization.
-   Palette values and coverage are displayed.

### Separation

-   Individual masks are generated.
-   Every plate shares the same canvas dimensions.
-   Plate coordinates remain aligned.
-   Composite preview can be reconstructed from the plates.

### Editing

-   Required editing tools work.
-   Changes are reflected in the preview.
-   Undo and redo restore the expected state.
-   Edits do not shift plate alignment.

### Preflight

-   Dimension and alignment problems are detected.
-   Warnings and blocking errors are distinguishable.
-   A preflight report can be generated.

### Export

-   PNG/TIFF files can be exported.
-   ZIP package can be generated.
-   Manifest contains the expected metadata.
-   Exported files can be reopened and inspected.

### Customer validation

-   Representative customer artwork is tested.
-   Results are compared with approved reference separations.
-   Operators review the output.
-   Export compatibility is checked in actual downstream software.

**Final MVP acceptance requires more than a working demo: it requires
successful testing against the agreed real-world workflow.**

------------------------------------------------------------------------

## 13. Validation Dataset

The development team should collect representative sample artwork.

Initial target: - 5--10 customer samples for the first technical
spike. - Expand the test dataset as more approved examples become
available.

Include different types: - Simple flat-colour artwork. - Designs with
many colours. - Complex motifs. - Dense patterns. - Gradients and
textures. - Anti-aliased edges. - Fine details. - Transparent artwork. -
Repeat-pattern designs. - High-resolution files.

For each sample, request: - Original source artwork. - Approved
separated plates. - Final accepted export package. - Relevant production
settings. - Known errors and manual corrections.

Customer permission and confidentiality terms must be agreed before
using their artwork.

------------------------------------------------------------------------

## 14. Key Risks

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Incorrect printing-process          Validate with production experts
  assumptions                         

  Complex artwork                     Support operator correction and
                                      clear workflow choices

  Incorrect separation                Compare against approved reference
                                      outputs

  Export incompatibility              Test in actual downstream software

  Colour mismatch                     Use agreed profiles and measurement
                                      conditions

  Large image performance             Background processing and
                                      benchmarks

  Accidental artwork modification     Preserve immutable originals and
                                      use non-destructive editing

  Customer data exposure              Private storage and tenant
                                      isolation

  Over-automation                     Keep corrections and production
                                      decisions under operator control
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 15. Open Product Decisions

These requirements are not yet confirmed and must not be invented during
development.

  Decision                                   Current status
  ------------------------------------------ ----------------
  Exact first printing process               OPEN
  Target machine or production line          OPEN
  Downstream software                        OPEN
  Maximum screen/ink count                   OPEN
  Required production resolution             OPEN
  Physical print dimensions                  OPEN
  Trapping and overlap rules                 OPEN
  Underbase/base requirements                OPEN
  Positive/negative output polarity          OPEN
  Exact first export contract                OPEN
  Spot-channel requirements                  OPEN
  Repeat types                               OPEN
  Layered or multichannel PSD requirements   OPEN
  Cloud or private deployment requirements   OPEN

The first prototype can use generic aligned colour masks, but
factory-specific production behaviour must wait for validation.

------------------------------------------------------------------------

## 16. Product Roadmap

  -----------------------------------------------------------------------
  Stage                               Main deliverable
  ----------------------------------- -----------------------------------
  0\. Discovery                       Customer workflow and sample
                                      requirements

  1\. Foundation                      Frontend, backend, database and
                                      project structure

  2\. Upload                          Artwork upload and metadata

  3\. Colour analysis                 Palette extraction and selection

  4\. Separation                      Individual aligned masks and
                                      composite preview

  5\. Editor                          Manual correction tools

  6\. Preflight                       Validation and quality report

  7\. Export                          PNG/TIFF, ZIP and manifest

  8\. Projects                        Saving, revisions and history

  9\. Pilot                           Real customer workflow testing

  10\. Production expansion           Factory profiles, channels and
                                      repeat tools

  11\. SaaS expansion                 Collaboration, roles, batch
                                      processing and administration

  12\. Advanced platform              AI assistance and advanced textile
                                      tools
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 17. Definition of Product Success

The first successful version of Textile Studio will allow a textile
operator to:

1.  Upload real artwork.
2.  Generate useful colour separations.
3.  Inspect every plate.
4.  Correct difficult regions.
5.  Validate basic structural requirements.
6.  Save the work and its revision.
7.  Export files that open correctly in the agreed downstream
    application.

The product must demonstrate measurable preparation-time improvement and
customer acceptance before expanding into more complex production
workflows.

**The first milestone is not a large collection of AI features. It is
one real customer workflow, correctly aligned separations, an accepted
export and measurable time saved.**

------------------------------------------------------------------------

**Document owner:** Founder / Product Owner\
**Document version:** 1.0\
**Status:** Initial development requirements\
**Source:** Textile Studio Master Product Requirements & Technical
Project Blueprint, Version 1.0, prepared 25 November 2026.
