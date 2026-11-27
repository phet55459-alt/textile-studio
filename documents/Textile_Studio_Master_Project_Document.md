# Textile Studio --- Master Product Requirements & Technical Project Blueprint

> Converted from the original PDF. Page markers are retained for
> reference; complex visual layouts may be represented as text.

```{=html}
<!-- PDF page 1 -->
```
Master Product Requirements & Technical Project Blueprint

Industrial textile artwork preparation, colour separation and
print-production workflow

DOCUMENT STATUS: Version 1.0 \| Working product blueprint for founder,
product, design and engineering handoff. Textile Studio is a provisional
product name.

Prepared: 25 November 2026

Initial market: Textile manufacturers, fabric printers, print houses and
prepress teams

```{=html}
<!-- PDF page 2 -->
```
1.  Executive Summary Textile Studio is a proposed B2B SaaS platform
    that helps textile designers, prepress operators and fabric-printing
    businesses convert artwork into accurate, editable colour
    separations and production assets. Its first job is to reduce the
    manual work involved in preparing designs for printing---especially
    creating a separate layer, channel or plate for each ink colour or
    screen.

A user uploads artwork, selects or confirms a separation workflow,
reviews automatically generated plates, corrects them, checks a
composite preview and exports production files. Human review remains
part of the workflow: the software assists the operator but does not
silently certify a file as production-safe. PRODUCT PRINCIPLE: Automate
repetitive artwork preparation; keep production-critical decisions
visible, editable and reviewable.

The initial opportunity is based on a reported workflow problem at
Chiripal Group: designers manually trace or draw colour regions/layers
over artwork so each printing colour can be prepared separately. This is
a discovery lead, not a complete technical specification. The exact
printing process, machine requirements, accepted file formats and
quality tolerances must be validated with the customer.

2.  Vision, Mission and Positioning Vision Become a trusted
    production-preparation workspace for textile printing teams---where
    artwork moves from design input to checked, editable production
    separations with less manual effort and fewer avoidable errors.

Mission Make textile artwork separation faster, more consistent and
easier to review by combining deterministic image-processing tools,
operator-friendly editing and machine-aware production profiles.

Positioning Textile Studio is not simply an AI textile image generator.
Its first value proposition is production workflow automation: reliable
separations, operator control, repeatable settings, traceable revisions
and exports that work in the customer's downstream production
environment.

Initial target customers - Textile manufacturers with in-house design
and prepress teams.

-   Rotary-screen, flat-screen, digital textile and other
    fabric-printing businesses, after validating supported processes.

-   Independent textile print houses and artwork-preparation studios.

-   Design studios preparing repeat patterns and print-ready artwork for
    manufacturers.

-   Enterprise groups needing shared libraries, approvals, batch
    processing and private artwork handling.

3.  The Problem and Commercial Opportunity

-   An approved design is not necessarily separated in the format
    required by the printing process.

-   A designer or prepress operator may manually trace, paint, select or
    redraw regions for each colour.

-   The work is repetitive and time-consuming, especially for intricate
    motifs, dense patterns or many colours.

-   Manual work can introduce inconsistent edges, missed pixels, gaps,
    overlaps, registration issues or rework.

-   The output may need additional reconstruction in Photoshop or
    another production application.

The commercial value should be measured in production outcomes: time
saved, reduced rework, repeatable output and confidence that files can
be checked in the tools used by the production team. CORE PROBLEM:
Textile print-preparation teams spend skilled human time converting
artwork into colour-specific production assets. Textile Studio automates
the first pass and gives operators precise tools to correct, validate
and export the result.

```{=html}
<!-- PDF page 3 -->
```
4.  Essential Concepts: Three Different Workflows Concept Meaning
    Example output Importance

Object separation Isolating visual objects or motifs. Flower, leaf,
border or background on Useful for editing motifs; does not separate
layers. automatically create print inks.

Colour separation / Splitting an image into colour-specific pixel One
layer per selected colour. Useful for editable artwork and layering
masks or editable layers. some print workflows.

Channeling / Creating named spot channels or Multichannel document with
one spot Closer to industrial screen/plate spot-channel separation
screen-specific separations according to a channel per screen.
preparation. print plan.

Production separation Preparing output according to machine, Approved
plate/positive files plus job Actual production target; requires
substrate, repeat, trapping, polarity and metadata. factory-specific
validation. downstream workflow.

IMPORTANT: A layer-per-colour PSD, a spot-channel document and a set of
production positives are not interchangeable. Model these as distinct
workflows and exporters.

5.  Product Scope and Release Strategy Release 0 --- Discovery and
    feasibility

-   Confirm print process, machine and downstream software.

-   Collect approved artwork examples and corresponding manually
    prepared outputs.

-   Document what 'correct separation' means to operators and production
    managers.

-   Build a narrow prototype against real customer files.

Release 1 --- MVP - Upload common raster artwork formats.

-   Automatic colour analysis and palette selection.

-   Generate colour masks/plates and a composite preview.

-   Manual correction: merge, split, recolour, brush, erase, fill and
    region cleanup.

-   Keep all plates aligned to identical canvas dimensions.

-   Export an agreed first set of formats with a manifest and preflight
    report.

-   Save projects, revisions and operator approval status.

Release 2 --- Production workflow - Saved factory/machine profiles,
after validation.

-   Spot-channel workflow and production-specific channel order.

-   Repeat inspection and repeat-aware processing.

-   Batch jobs, team roles, review/approval and version comparison.

-   Advanced colour management and process-specific controls.

Release 3 --- Broader textile platform - Colourways, palette libraries
and colour matching.

-   Motif/object extraction, vectorization and artwork cleanup.

-   Repeat design tools and textile-specific generation/variation.

-   Workflow automation, integrations, API and enterprise deployment
    options.

```{=html}
<!-- PDF page 4 -->
```
MVP DISCIPLINE: Do not build a generic AI design suite before the first
separation workflow proves value on real factory artwork.

6.  User Personas and Jobs To Be Done Persona Goal Typical actions
    Success

Textile designer Prepare or adapt artwork for Upload, choose palette,
inspect motifs, correct Less repetitive tracing; creative print. masks
and save versions. intent preserved.

Prepress operator Create reliable separations for Set screen
count/order, inspect plates, adjust Files pass downstream checks a
specific process. overlaps, run preflight and export. with minimal
correction.

Production manager Ensure output is usable and Review proof, compare
versions, approve/reject Fewer surprises and clear consistent. and
inspect job metadata. accountability.

Studio/IT administrator Manage people, jobs and Invite users, assign
roles, manage storage, Controlled access and predictable security.
profiles and audit records. operations.

Primary job story When I receive artwork that needs to be printed on
fabric, I want to generate the required colour separations quickly,
inspect and correct them, and export files in the format my production
workflow accepts---so I spend less time manually tracing and less time
fixing preventable errors.

7.  Core User Journey

8.  Create a production job and enter a job name or customer reference.

9.  Upload artwork and confirm dimensions, resolution and colour mode.

10. Choose the workflow: colour layers, spot channels or a validated
    production profile.

11. Run colour analysis and review the suggested palette/screen count.

12. Generate separations and inspect the composite plus each individual
    plate.

13. Correct the result: rename, merge, split, reorder or remove colours
    as allowed.

14. Run preflight checks and review warnings.

15. Save a revision and submit for approval if required.

16. Export the agreed production files and manifest.

17. Reopen the job later to inspect, revise or reproduce the output.

18. Functional Requirements \### 8.1 Project and file intake

-   Support PNG and JPEG in the first prototype; add TIFF and PSD after
    library and performance validation.

-   Display file name, dimensions, pixel count, resolution metadata when
    present, colour mode and file size.

-   Allow physical output width/height and target DPI to be set when
    required by the production process.

-   Warn when source resolution is insufficient for the requested output
    size.

-   Preserve the original uploaded file as an immutable source asset.

-   Create a job record with owner, timestamps, source checksum, status
    and revision history.

### 8.2 Colour analysis

-   Detect unique colours and estimate a useful palette.

-   Support exact colour extraction for indexed or flat artwork.

```{=html}
<!-- PDF page 5 -->
```
-   Support palette reduction to a user-selected number of colours.

-   Allow manual palette entry or import where feasible.

-   Show swatches, names/IDs, pixel coverage and percentage coverage.

-   Allow selected colours to be locked during palette optimization.

-   Distinguish exact colour values from approximate/quantized values.

### 8.3 Separation generation

-   Generate one mask per selected colour or channel.

-   Maintain identical canvas size and pixel alignment for every plate.

-   Provide composite preview and individual plate preview.

-   Configure background and transparency handling.

-   Link source image and generated separation outputs.

-   Record algorithm and settings used for each revision.

### 8.4 Separation editor

-   Brush and eraser with adjustable size.

-   Region fill and connected-region selection.

-   Merge plates and split a colour into separate plates.

-   Reassign a selected region to another colour.

-   Rename plates and edit swatch metadata.

-   Toggle plate visibility and isolate a single plate.

-   Undo/redo and non-destructive revision history.

-   Zoom, pan, fit-to-screen and pixel-level inspection.

-   Checkerboard or configurable background for transparent areas.

8.5 Channeling workflow --- validate before implementation - Named spot
channel per screen/ink where the target workflow requires it.

-   Operator-controlled screen/ink count, names, order and role.

-   Reorder screens without losing channel identity.

-   Base/ground and trapping controls only when customer process is
    documented.

-   Channel-specific positive/negative output only after downstream
    polarity is confirmed.

-   Keep channeling separate from simple colour-layer export.

8.6 Repeat tools --- planned - Display repeat dimensions and boundary.

-   Support only repeat types confirmed by target customers (for example
    straight, half-drop, brick or mirror).

-   Check edge continuity and show seam warnings.

-   Preview the design tiled across a grid.

-   Do not claim production correctness from visual tiling alone;
    validate dimensions and seam criteria.

### 8.7 Preflight and quality checks

-   Check expected canvas dimensions for every plate.

-   Check plate alignment and origin consistency.

-   Flag empty plates, unexpected colours and missing palette entries.

```{=html}
<!-- PDF page 6 -->
```
-   Check target DPI and physical dimensions when specified.

-   Flag suspicious tiny isolated regions and unintended holes/gaps
    where feasible.

-   Separate warnings from blocking errors.

-   Attach a preflight report to the exported job.

### 8.8 Export

-   Candidate initial exports: aligned PNG or TIFF per plate, ZIP
    bundle, composite preview and JSON/CSV manifest.

-   Layered PSD export is a separate feature and must be validated in
    target Photoshop versions.

-   Multichannel PSD export is a separate requirement and must be tested
    with downstream software.

-   Include job ID, revision, plate name, colour value, dimensions, DPI
    and export timestamp in the manifest.

-   Do not label generic raster exports as machine-ready positives until
    specifications are confirmed.

### 8.9 Team workflow and administration

-   Projects belong to an organization/workspace.

-   Roles: Owner/Admin, Designer, Prepress Operator, Reviewer/Approver
    and Viewer.

-   Support review notes, approval status and job history.

-   Suggested statuses: Draft, Processing, Needs Review, Approved,
    Exported and Archived.

-   Record who changed or approved production-critical settings.

-   Manage users, roles, storage, usage, factory profiles and processing
    failures.

9.  Non-Functional Requirements Area Requirement / target approach

Reliability A failed job must not corrupt source files or approved
revisions.

Performance Set benchmarks using representative artwork; show progress
for long jobs.

Scalability Separate web/API services from CPU/GPU workers; queue
expensive jobs.

Accuracy Measure against customer-approved reference outputs, not demo
images.

Security Tenant isolation, access control, encrypted transport and
auditable access.

Privacy Private-by-default artwork; no model training without explicit
opt-in.

Usability Compare composite and individual plates without losing
context.

Traceability Record input checksum, settings, algorithm version, edits,
approvals and exports.

Portability Exports usable outside the SaaS; avoid proprietary lock-in.

Maintainability Modular image processing, UI, export adapters and
production profiles.

```{=html}
<!-- PDF page 7 -->
```
10. Recommended Technical Architecture Layer Recommended technology
    Purpose

Frontend Next.js, React, TypeScript, Tailwind CSS Web app, workspace,
admin and responsive UI.

Canvas/editor Konva.js or Fabric.js Preview, selection, brush/eraser and
plate editing.

Backend API Python + FastAPI Projects, users, job orchestration,
settings and exports.

Image processing OpenCV, NumPy, Pillow Palette analysis, masks,
morphology, pixel operations and image IO.

Database PostgreSQL Users, organizations, jobs, profiles, revisions and
audit events.

Queue/cache Redis + Celery or Dramatiq Background jobs, progress,
retries and worker coordination.

File storage S3-compatible object storage Original files, plates,
previews and export bundles.

Workers CPU workers first; GPU when justified Asynchronous image
processing and later AI inference.

Monitoring Sentry, structured logs and metrics Errors, performance and
operations.

High-level system flow Browser UI → API/authentication → job record in
PostgreSQL → source file in object storage → queue → image-processing
worker → plate outputs/previews in object storage → job status update →
browser review/editor → export service → ZIP/TIFF/PSD package.

Architecture principles - Keep deterministic image processing separate
from AI inference. Use conventional algorithms for exact masks and file
manipulation wherever possible.

-   Use AI for assistance---artwork understanding, region suggestions or
    cleanup recommendations---not as the only authority for pixel-level
    production output.

-   Use adapters for each export format and production profile.

-   Version algorithms and settings so jobs can be reproduced or
    compared.

-   Separate tenant data at database, storage and authorization layers.

-   Start with a modular monolith plus separate workers; avoid premature
    microservices.

Suggested repository structure textile-studio/ apps/ web/ \# Next.js
application api/ \# FastAPI application workers/ \# Background
processing workers packages/ ui/ \# Shared UI components contracts/ \#
API schemas and shared types engines/ palette/ \# Palette extraction and
quantization separation/ \# Colour masks and plate generation
editor_ops/ \# Merge, split, fill, brush, morphology repeat/ \# Repeat
checks and tiling tools color_management/ \# Colour profiles and
measurement utilities preflight/ \# Validation and reports exporters/ \#
PNG, TIFF, PSD and bundles infrastructure/ docker/ deployment/ database/
docs/ product/ technical/ customer-validation/

```{=html}
<!-- PDF page 8 -->
```
11. Image Processing Strategy MVP processing pipeline

12. Decode and normalize input while preserving the original source.

13. Inspect metadata: dimensions, colour mode, alpha channel and
    embedded resolution.

14. Create a working representation and preserve source colour values.

15. Analyze colour distribution and generate a candidate palette.

16. For clean flat artwork, map pixels to exact palette entries where
    possible.

17. For near-colours, offer palette quantization with a visible quality
    trade-off.

18. Generate one binary or grayscale mask per palette entry.

19. Apply only operator-selected cleanup; do not silently alter
    production geometry.

20. Render composite and individual plate previews.

21. Run alignment, dimensions and configured preflight checks.

22. Export the requested bundle and record all settings.

Technical considerations - Exact extraction works well for flat-colour
artwork; anti-aliased edges and gradients can create many near-colours.

-   Palette quantization reduces colours but may change appearance and
    must be reviewed.

-   Connected-component analysis can identify isolated specks, but
    automatic removal should be conservative.

-   Morphological dilation/erosion can support cleanup; do not present
    generic morphology as production-safe trapping without validation.

-   Screen appearance does not guarantee printed colour. Colour
    management needs known profiles, measurement conditions and agreed
    references.

-   Large artwork requires memory-aware processing, background workers
    and possibly tiled operations.

Later advanced capabilities - Region-aware separation using segmentation
assistance.

-   Gradient and halftone workflows if required by the target process.

-   CMYK or other process-colour conversion where appropriate.

-   Spot colour matching against agreed references.

-   Vector output for suitable artwork.

-   Batch processing and reusable factory profiles.

12. Factory Profiles and Production Configuration A factory profile
    stores validated settings for a specific production workflow. It
    should reduce repeated setup without hiding settings or applying
    unverified defaults.

Profile field Purpose Must validate

Process type Rotary screen, flat screen, digital textile or other.
Actual process and supported equipment.

Machine / line Customer-defined machine identifier. Whether settings
vary by machine.

Output dimensions Artwork width, repeat length and units. Measurement
conventions and tolerances.

Resolution Target DPI or other output resolution. RIP/engraving workflow
requirements.

Colour/screen count Allowed or typical number of inks/screens. Minimum,
maximum and exceptions.

```{=html}
<!-- PDF page 9 -->
```
Profile field Purpose Must validate

Screen/ink order Production sequence and naming. Who owns and approves
ordering.

Trapping / overlap Process-specific expansion or overlap.
Operator-approved values and test cases.

Base / ground Underbase or ground behaviour, if applicable. Exact
process logic and terminology.

Polarity Positive/negative output per plate. Target software and
film/CTS conventions.

Colour references Customer palette, Lab values or approved swatches.
Reference system and measurement conditions.

Export package File format, naming and folder structure. Accepted
production example.

DO NOT ASSUME: Do not assume every textile printer uses the same screen
count, trapping, base, polarity, DPI, repeat rules or file format.
Profiles must be validated per process and customer.

13. User Interface and Main Screens Screen Key elements

Dashboard Recent jobs, status, create job, team activity and usage.

New Job Upload, file checks, job reference and workflow selection.

Separation Workspace Artwork canvas, plate list, composite toggle, zoom,
palette and editing tools.

Plate Inspector Single-plate view, swatch/name, coverage, visibility and
edit controls.

Preflight Pass/warning/error list, affected plate and recommended
action.

Export Output type, profile, naming, included files and export summary.

Job History Versions, operator edits, approval notes, exports and
timestamps.

Factory Profiles Profile list, machine/process configuration, version
and approver.

Team & Admin Members, roles, workspace settings, usage and audit
history.

Workspace layout recommendation - Left panel: tools and plate list.

-   Center: artwork canvas and composite/individual plate preview.

-   Right panel: selected plate settings, swatch, coverage and editable
    properties.

-   Top bar: job name, undo/redo, zoom, save state, preflight and
    export.

-   Bottom/status area: processing state, dimensions, resolution and
    warnings.

Prioritize pixel inspection and operator speed. Avoid a consumer-style
prompt-first interface for the industrial workflow.

14. Competitive Landscape and Differentiation Textile Designer AI is a
    relevant public competitor/reference product. Its published feature
    set includes colour layering, channeling, repeat tools, colourways,
    colour matching, object layering and other textile design utilities.
    This indicates an active category and establishes a feature baseline
    customers may encounter.

Use public product descriptions as market research only. Textile Studio
must independently design and implement its algorithms, UI, data model
and brand. Do not copy proprietary code, private data, branding, UI
assets or implementation.

Differentiation opportunities to test - Factory-specific profiles with
transparent, validated settings.

-   Detailed operator correction and plate inspection.

```{=html}
<!-- PDF page 10 -->
```
-   Preflight checks and clear warnings before export.

-   Revision history, approvals and traceability for production jobs.

-   Private-by-default artwork handling and explicit opt-in for model
    training.

-   Batch processing and workflow integration for larger print houses.

-   Customer-specific output packages tested against actual downstream
    tools.

-   A focused, reliable separation product before expanding into a broad
    feature catalogue.

15. Security, Privacy and Customer Data

-   Treat artwork, designs, palettes and production settings as
    confidential business assets.

-   Use organization-level tenant isolation and role-based
    authorization.

-   Encrypt traffic in transit and apply secure object-storage policies.

-   Use expiring signed links for downloads where appropriate.

-   Define retention, deletion, backup and recovery policies.

-   Do not train models on customer artwork unless the customer
    explicitly opts in under clear terms.

-   Maintain audit events for upload, download, export, profile changes,
    approvals and permission changes.

-   Offer enterprise retention or deployment arrangements only when
    operationally and contractually supportable.

-   Never expose one customer's files, names, profiles or outputs to
    another tenant.

16. Business Model and Pricing Hypotheses Pricing must be validated
    through interviews and pilot usage. Do not lock pricing based only
    on competitor price cards or assumed willingness to pay.

Plan concept Customer Possible packaging

Starter Small designer or print-prep studio. Monthly jobs/credits, basic
exports and limited storage.

Professional Small-to-mid-size production team. Higher volume, advanced
editor, saved profiles and collaboration.

Business Factory or multi-user print house. Seats, batch jobs,
approvals, storage and priority support.

Enterprise Large manufacturing group. Custom volume, SSO, audit, API,
private deployment options and SLA.

Potential pricing metrics - Jobs processed per month.

-   Number of users/seats.

-   Processing volume or file-size tier.

-   Advanced production profiles and workflow capabilities.

-   Enterprise support, integrations and deployment requirements.

Avoid charging purely per click or tiny edit if it discourages operators
from refining a plate. A predictable monthly allowance plus transparent
overage may be easier for B2B buyers.

17. Customer Discovery Plan --- Chiripal and Similar Prospects The
    Chiripal discussion is the initial discovery lead. The next step is
    to understand the production workflow and obtain representative test
    material---not to pitch a finished platform before the technical
    requirements are known.

```{=html}
<!-- PDF page 11 -->
```
Questions for the customer 1. Which exact printing process is used for
the designs in scope?

2.  Which machine, line or production setup should the first prototype
    target?

3.  What software receives the separated artwork downstream?

4.  What source file types do designers usually receive: JPG, PNG, TIFF,
    PSD, AI, PDF or others?

5.  What are typical artwork dimensions, physical print width, repeat
    length and resolution?

6.  How many colours/screens are common, and what is the maximum in real
    jobs?

7.  Are designs flat-colour, gradient, textured, photographic or mixed?

8.  How are anti-aliased edges and near-colours handled today?

9.  What does the designer manually do for each colour, and which steps
    consume the most time?

10. Are there rules for screen order, trapping, base/ground, overlap or
    underbase?

11. What output file formats and naming conventions are accepted?

12. Does the downstream system require positive or negative plates?

13. What repeat types are used and how is repeat continuity checked?

14. How is colour accuracy judged: visual reference, customer swatch,
    Lab values or another method?

15. What are common errors or reasons a separation is rejected?

16. Who reviews and approves the final separated artwork?

17. How many designs are processed per day, week or month?

18. What is the current average manual preparation time per design?

19. Can the customer provide 5--10 sample source artworks and approved
    final separations under an NDA?

20. What would make the customer trust a pilot output enough to use it
    in production?

Sample data request - 5--10 source artworks: simple, typical and
difficult examples.

-   Corresponding manually prepared, approved separations.

-   One example of the final accepted export package.

-   Written description of machine/software settings used.

-   Known failure cases and operator corrections.

-   Permission to use samples for development/testing, with
    confidentiality and deletion terms.

```{=html}
<!-- PDF page 12 -->
```
18. Validation Metrics and Acceptance Criteria Metric Measurement Target
    approach

Time saved Compare manual and assisted time on same designs. Set
baseline; agree material reduction with customer.

Plate correctness Compare generated plates with approved references and
Define acceptable mismatch by design/process. operator review.

Correction time Track time spent fixing generated separations.
Meaningfully lower than fully manual preparation.

Export acceptance Open output in actual downstream application and run
No structural/format failures on agreed pilot cases. checks.

Alignment Check dimensions, origin and registration across plates. Exact
alignment unless specification says otherwise.

Repeat quality Inspect seams and dimensions against approved references.
Customer-approved repeat tests.

Reliability Track job success, retry and failure rates. Set after
workload testing.

Adoption Observe repeat use during pilot. At least one team uses it
across multiple real jobs.

GO / NO-GO: Proceed to a paid pilot only when representative files are
handled, exports open correctly in the target workflow, and operators
confirm that correction time is meaningfully lower.

19. Prototype and MVP Roadmap Stage Work Exit condition

20. Discovery Interview designer, prepress operator and production lead;
    collect Workflow map, sample set, output specification and
    samples/specifications. open questions.

21. Technical spike Build upload, metadata inspection, exact colour
    extraction and Prototype runs on customer samples. palette preview.

22. Separation engine Generate aligned masks, composite preview and
    individual plate Operator can inspect every plate. views.

23. Editor Implement merge, split, brush, erase, fill, recolour and
    undo/redo. Operator can correct difficult cases.

24. Export Generate agreed plate files, ZIP package and manifest; test
    Customer can open output in actual software. downstream.

25. Pilot Run real jobs with operator supervision; record timing and
    Evidence of time saved and production acceptance. corrections.

26. SaaS hardening Organizations, roles, storage, job history, billing,
    monitoring and Reliable limited commercial MVP. security.

```{=html}
<!-- PDF page 13 -->
```
Suggested 10-working-day prototype sprint Day Focus Output

1 Customer interview and process mapping. Workflow and question log.

2 Collect sample artwork and approved outputs. Curated test set.

3 Metadata inspection and exact colour extraction. First palette
analysis.

4 Palette reduction and mask generation. Initial plate generator.

5 Composite and individual plate preview. Reviewable prototype.

6 Merge, split, recolour and cleanup. Basic operator editor.

7 Difficult samples and reference comparison. Error list and quality
report.

8 Aligned plate export and manifest. First export package.

9 Open outputs in downstream software. Compatibility findings.

10 Operator review and time comparison. Pilot decision and backlog.

20. MVP Backlog and Priorities Priority Feature Reason

P0 Upload and source metadata Foundation for every job.

P0 Automatic palette analysis Core entry point to separation.

P0 Exact colour masks / plate generation Core product value.

P0 Composite and per-plate preview Required for operator trust.

P0 Merge, split, recolour, brush, erase and fill Human correction is
essential.

P0 Aligned PNG/TIFF export and ZIP manifest First usable handoff,
pending format confirmation.

P0 Preflight dimensions/alignment checks Prevents basic export mistakes.

P0 Job save and revision record Repeatable work.

P1 Validated spot-channel workflow Important after process discovery.

P1 Factory profiles Faster and more consistent repeated jobs.

P1 Repeat inspection High relevance for textile artwork.

P1 Team review and approvals Supports factory workflow.

P1 Batch processing Value for high-volume customers.

P2 Colourways and palette libraries Broader textile workflow.

P2 Colour matching and advanced colour management Needs agreed
reference/measurement setup.

P2 Motif extraction and vectorization Useful adjacent capability, not
MVP-critical.

P2 AI design generation and workflow builder Avoid distracting from
production workflow.

```{=html}
<!-- PDF page 14 -->
```
21. Risks and Mitigations Risk Why it matters Mitigation

Wrong process A visually correct separation may be unusable Validate
process, machine, software and sample outputs. assumption on the target
machine.

Artwork complexity Gradients, textures and anti-aliasing make Offer
modes, show trade-offs and support operator correction. separation
ambiguous.

False production A generic export may be mistaken for Use validated
profiles, preflight and clear status labels. confidence machine-ready
output.

Colour mismatch Screen appearance does not equal printed Use agreed
profiles and physical measurement conditions. result.

Large-file performance High-resolution artwork can consume substantial
Background workers, tiled processing and benchmarks. memory/time.

Competitor feature breadth A broad catalogue can distract from the core
Win on the first validated workflow before expanding. wedge.

Customer confidentiality Artwork may be commercially sensitive.
Private-by-default storage, tenant isolation and clear terms.

Export incompatibility A file may look correct but fail downstream. Test
actual target applications and approved fixtures.

Over-automation Automatic cleanup may damage design intent.
Non-destructive edits, warnings and human approval.

22. Team and Ownership Role Responsibilities

Founder / Product Owner Customer discovery, prioritization, commercial
strategy, pilot relationship and final product decisions.

Product / UX Designer Operator workflow, workspace layout, interaction
design and usability testing.

Frontend Engineer Dashboard, canvas workspace, plate controls, project
management and export UI.

Backend Engineer API, database, auth, storage, job orchestration and
organization model.

Image Processing Engineer Palette analysis, masks, separation
algorithms, editor operations and exporters.

QA / Domain Reviewer Test fixtures, downstream compatibility, edge cases
and acceptance.

Textile Production Expert Validate machine/process rules, plate
requirements, trapping and production acceptance.

A small team may combine roles, but access to a real textile prepress
operator or production specialist is essential. Engineering assumptions
should not replace production-domain validation.

23. Open Product Decisions Decision Options to validate Status / working
    recommendation

Separation scope Colour layering; channeling; both. Open. Build
colour-mask foundation, then validate both.

Printing process Rotary; flat screen; digital textile; multiple. Open.
Confirm with Chiripal.

Launch sequence Textile pilot first; parallel launch; other. Working
recommendation: Textile first.

Team model Shared; separate; mixed. Likely shared core engineering with
clear feature ownership.

Deployment Cloud; cloud then private; on-prem from day one. Cloud pilot
unless customer requirements dictate otherwise.

First export PNG/TIFF plates; layered PSD; multichannel PSD; Open.
Decide from downstream software requirements. customer-specific.

```{=html}
<!-- PDF page 15 -->
```
24. What Not to Build Yet

-   A full AI image generator before the separation workflow is
    validated.

-   Every competitor feature just to appear feature-rich.

-   Generic trapping, underbase, halftone or registration defaults
    without process specifications.

-   Complex enterprise/on-prem deployment before a real buyer requires
    it.

-   A large microservices architecture for an unvalidated MVP.

-   Automatic colour correction that silently changes approved artwork.

-   Claims such as '100% print-ready' or 'zero errors' before real-world
    acceptance testing.

25. Immediate Next Actions

26. Arrange a discovery session with a textile designer, prepress
    operator and production manager.

27. Ask for 5--10 representative source artworks and approved manually
    separated outputs.

28. Identify the exact printing process, machine/line and downstream
    software.

29. Obtain an accepted export package and document naming, resolution,
    dimensions, polarity and file structure.

30. Choose one narrow sample workflow for the first prototype.

31. Build the deterministic palette and mask engine before adding
    AI-heavy features.

32. Test every export in the customer's actual downstream application.

33. Measure baseline manual time and assisted correction time.

34. Run a supervised pilot and collect operator feedback before
    expanding scope.

35. Definition of the First Successful Product The first successful
    version of Textile Studio is not the version with the most AI tools.
    It is the version where a textile operator can upload a real job,
    generate useful colour separations, correct the result without
    fighting the interface, pass agreed preflight checks and export
    files that open correctly in the customer's actual production
    workflow. FIRST MILESTONE: One real customer workflow. Real customer
    artwork. Correctly aligned plates. Accepted export. Measurable time
    saved. A repeatable pilot process.

```{=html}
<!-- PDF page 16 -->
```
Appendix A --- Glossary Term Working definition

Artwork Source design image or document being prepared for printing.

Plate / separation File or channel representing one ink, colour or
printing element.

Spot colour Separately defined ink colour rather than a colour built
from process components.

Mask Pixel map indicating where a colour or plate is present.

Channel Stored image component used to represent a colour/ink
separation.

Composite preview Visual reconstruction of the artwork using all
selected plates.

Trapping Controlled overlap/spread between adjacent colour regions to
reduce gaps caused by registration variation.

Underbase / base Process-dependent supporting layer or print element;
exact meaning must be validated.

Repeat Tile or pattern unit designed to join seamlessly across fabric.

Preflight Checks performed before output is released to production.

RIP Raster Image Processor or downstream software preparing image data
for a printing device/process.

DPI Dots per inch; a resolution measure relevant to physical output.

Lab / Delta E Colour-space and colour-difference concepts requiring
agreed profiles and measurement conditions.

Appendix B --- Reference and Validation Notes This document is a product
and engineering blueprint based on the founder's described customer
problem and prior public competitor review. It is not a validated
machine specification, legal agreement, production guarantee or final
pricing proposal.

-   Textile Designer AI was reviewed as a public competitor/reference,
    including its published Colour Layering and Channeling workflows.

-   Competitor descriptions are used for category benchmarking only.
    Textile Studio must independently design and implement its
    algorithms, UI, data model and brand.

-   All process-specific details---including rotary/flat/digital
    workflow, screen count, trapping, underbase, output polarity,
    resolution and accepted file types---must be confirmed with the
    target customer.

-   Before handling customer artwork, agree confidentiality, permitted
    development use, access controls and deletion/retention terms.

Recommended follow-on artifact: a customer-specific Technical Production
Specification containing the confirmed machine profile, sample fixtures,
acceptance tests and exact export contract.
