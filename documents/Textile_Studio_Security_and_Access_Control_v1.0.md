# TEXTILE STUDIO

## Security and Access Control Document

**Document version:** 1.0\
**Status:** Proposed security and access-control specification\
**Related documents:** Textile Studio PRD v1.0; Textile Studio Technical
Architecture v1.0\
**Product type:** B2B SaaS -- Industrial Textile Artwork Preparation\
**Classification:** Internal product and engineering working document

------------------------------------------------------------------------

## 1. Purpose

This document defines the proposed security, privacy, user-access and
data-protection requirements for Textile Studio.

Textile Studio may store commercially sensitive customer assets,
including: - Original textile artwork and design files. - Colour
palettes and separation plates. - Customer-specific production
settings. - Factory or machine profiles. - Revision history and operator
edits. - Preflight reports and exported production packages. - Team
membership, approval and activity records.

These assets must be treated as confidential business information. The
purpose of this document is to establish how users should be
authenticated, what they may access, how customer data should be
isolated, and how important security events should be recorded.

This is a proposed specification. It does not claim that the controls
described here have already been implemented or independently audited.

## 2. Security Objectives

Textile Studio must:

1.  Keep each organization's data isolated from every other
    organization.
2.  Give users access only to the work and actions permitted by their
    role.
3.  Keep artwork private by default.
4.  Protect files during upload, storage, processing and download.
5.  Record important access and production-related changes.
6.  Preserve approved revisions and prevent unauthorized modification.
7.  Provide clear retention, deletion, backup and recovery rules.
8.  Never use customer artwork to train AI models unless the customer
    explicitly opts in under clear terms.
9.  Make security controls enforceable by the backend, not only by the
    user interface.
10. Offer enterprise retention or deployment arrangements only when they
    can be operationally and contractually supported.

## 3. Security Principles

### 3.1 Confidentiality

Artwork, designs, palettes and production settings are confidential
business assets. They must not be publicly accessible by default.

### 3.2 Organization-level tenant isolation

Every organization is a separate tenant. One customer must never be able
to access another customer's files, names, profiles or outputs.

### 3.3 Least privilege

Users receive only the permissions needed for their assigned work.
Administrative permissions must not be given to ordinary designers or
viewers by default.

### 3.4 Backend-enforced authorization

Every protected API operation must verify the user's identity,
organization membership, role and resource access. Hiding a button in
the frontend is not a security control.

### 3.5 Traceability

Important actions must be attributable to a user or system process, with
a timestamp and relevant resource reference.

### 3.6 Secure-by-default file handling

Uploaded files and generated outputs remain private. Download access
should be explicitly authorized and, where appropriate, provided through
expiring signed links.

### 3.7 Explicit customer choice for AI training

Customer artwork must not be used for model training unless the customer
has explicitly opted in under clear terms.

------------------------------------------------------------------------

## 4. Users, Organizations and Roles

### 4.1 Organization model

A customer workspace is represented by an Organization.

An organization can contain: - Multiple users. - Projects and production
jobs. - Artwork assets and generated plates. - Factory profiles. -
Revisions and approvals. - Export packages. - Audit history.

A user may belong to one or more organizations. Membership and role are
evaluated separately for each organization.

### 4.2 Roles identified in the product blueprint

The product blueprint identifies these roles:

1.  Owner/Admin
2.  Designer
3.  Prepress Operator
4.  Reviewer/Approver
5.  Viewer

The permission matrix below is a proposed implementation interpretation
of those role names. Exact permissions should be confirmed with pilot
customers before production release.

### 4.3 Proposed role responsibilities

  -----------------------------------------------------------------------
  Role                                Main responsibility
  ----------------------------------- -----------------------------------
  Owner/Admin                         Manage workspace, members, roles,
                                      settings and organization-level
                                      resources

  Designer                            Create jobs, upload artwork,
                                      analyze palettes and prepare
                                      editable artwork

  Prepress Operator                   Inspect and correct separations,
                                      run preflight and prepare export
                                      packages

  Reviewer/Approver                   Review revisions, add notes and
                                      approve or reject submitted work

  Viewer                              View permitted projects, previews,
                                      status and approved outputs
  -----------------------------------------------------------------------

### 4.4 Proposed permission matrix

Legend: **Yes** = allowed by default in this proposal; **Scoped** =
allowed only for assigned/permitted resources; **No** = not allowed by
default.

  -----------------------------------------------------------------------------------------
  Action             Owner/Admin     Designer     Prepress   Reviewer/Approver       Viewer
                                                  Operator                     
  ---------------- ------------- ------------ ------------ ------------------- ------------
  View                       Yes       Scoped       Scoped              Scoped       Scoped
  organization                                                                 
  dashboard                                                                    

  View permitted             Yes       Scoped       Scoped              Scoped       Scoped
  projects                                                                     

  Create                     Yes          Yes          Yes                  No           No
  projects/jobs                                                                

  Upload artwork             Yes          Yes          Yes                  No           No

  View source                Yes       Scoped       Scoped              Scoped       Scoped
  artwork                                                                      

  Run colour                 Yes          Yes          Yes                  No           No
  analysis                                                                     

  Generate                   Yes          Yes          Yes                  No           No
  separations                                                                  

  Edit plates and            Yes          Yes          Yes                  No           No
  masks                                                                        

  Save a new                 Yes          Yes          Yes                  No           No
  revision                                                                     

  Run preflight              Yes          Yes          Yes              Scoped           No

  Submit revision            Yes          Yes          Yes                  No           No
  for review                                                                   

  Add review notes           Yes       Scoped       Scoped                 Yes           No

  Approve/reject             Yes           No           No                 Yes           No
  revision                                                                     

  Export files               Yes       Scoped          Yes              Scoped           No

  Download                   Yes       Scoped       Scoped              Scoped       Scoped
  approved exports                                                             

  Manage factory             Yes           No       Scoped                  No           No
  profiles                                                                     

  Invite/remove              Yes           No           No                  No           No
  members                                                                      

  Change member              Yes           No           No                  No           No
  roles                                                                        

  View audit                 Yes           No           No                  No           No
  history                                                                      

  Manage                     Yes           No           No                  No           No
  organization                                                                 
  settings                                                                     
  -----------------------------------------------------------------------------------------

**Important:** The matrix is a starting proposal, not a
customer-approved policy. In particular, access to source artwork,
export downloads, factory profiles and approval authority should be
confirmed with each pilot customer.

### 4.5 Role assignment rules

-   Every user must have an organization membership before accessing
    organization resources.
-   A user's role is attached to the membership, not globally to the
    user.
-   Only an authorized Owner/Admin may invite members or change roles.
-   Role changes must take effect on subsequent authorization checks.
-   Removing a member must revoke their access to the organization.
-   A user must not be able to grant themselves a higher role.
-   Sensitive role changes must create audit events.
-   Avoid allowing a user to approve their own work by default; confirm
    the customer's approval policy.

------------------------------------------------------------------------

## 5. Authentication and Session Access

Authentication confirms who the user is. Authorization determines what
that user can do.

### 5.1 Authentication requirements

The application must: - Require authentication for private workspace
resources. - Use a secure authentication implementation or trusted
identity provider. - Never store plaintext passwords. - Use secure
password hashing if the application manages passwords itself. - Support
logout and session invalidation. - Protect account recovery and
password-reset flows. - Apply rate limiting to login and recovery
endpoints. - Avoid revealing whether a particular email address has an
account in public error responses.

### 5.2 Session security

Recommended controls: - Use secure, HTTP-only cookies for browser
sessions where applicable. - Apply appropriate SameSite cookie
settings. - Use TLS for authenticated traffic. - Set session expiry and
renewal rules. - Revoke sessions after logout, account suspension or
membership removal where applicable. - Protect state-changing requests
against cross-site request forgery when cookie-based authentication is
used. - Do not store long-lived secrets in browser local storage.

Exact session lifetime, identity provider and multi-factor
authentication policy remain implementation/customer decisions.

### 5.3 Multi-factor authentication

MFA is recommended for Owner/Admin accounts and should be considered for
all users handling production artwork. Whether MFA is mandatory for the
MVP or an enterprise feature remains open.

### 5.4 Account lifecycle

The system should support: - Invitation. - Invitation acceptance. -
Account activation. - Role change. - Membership suspension/removal. -
Session revocation. - Account recovery.

The application must not leave active access behind after a member is
removed from an organization.

------------------------------------------------------------------------

## 6. Organization-Level Tenant Isolation

Tenant isolation is a critical requirement.

### 6.1 Database isolation

Every organization-owned record must contain an organization identifier
or be reachable only through a parent record that is securely scoped to
an organization.

Examples include: - Projects. - Jobs. - Artwork assets. - Revisions. -
Processing runs. - Palettes and plates. - Preflight reports. -
Exports. - Factory profiles. - Audit events.

### 6.2 Authorization sequence

For every protected request:

1.  Authenticate the user.
2.  Identify the active organization context.
3.  Verify that the user is a member of that organization.
4.  Load the requested resource using organization-scoped queries.
5.  Verify the user's role and resource-level permission.
6.  Perform the action only after all checks pass.
7.  Record an audit event when the action is security-sensitive or
    production-critical.

Never trust an organization ID, project ID, job ID or asset ID supplied
by the browser without verifying the relationship and access rights.

### 6.3 Storage isolation

-   Store customer assets in private storage.
-   Use organization-scoped object keys or equivalent access boundaries.
-   Do not expose public bucket access.
-   Do not allow users to guess another organization's object key and
    retrieve its contents.
-   Validate organization and resource ownership before creating a
    download link.
-   Keep internal storage credentials on the server/worker side.

### 6.4 Cross-tenant testing

Automated tests must verify that: - Organization A cannot read
Organization B's project. - Organization A cannot download Organization
B's artwork. - Organization A cannot access Organization B's exports. -
Organization A cannot view or modify Organization B's factory
profiles. - A removed member cannot continue using previously issued
access. - Changing an ID in an API request does not bypass
authorization.

------------------------------------------------------------------------

## 7. Artwork and File Security

### 7.1 Confidential asset handling

Treat the following as confidential: - Uploaded source artwork. -
Working and normalized images. - Palette and colour data. - Separation
masks and plates. - Composite previews. - Customer-specific production
settings. - Exported production files.

### 7.2 Upload controls

The upload service should: - Require an authenticated, authorized
user. - Check actual file content/signature, not only extension. - Allow
only supported formats. - Enforce configurable file-size and
image-dimension limits. - Reject corrupt or unsupported files safely. -
Generate internal asset identifiers. - Store the original file as an
immutable source asset. - Calculate a checksum for integrity and
traceability. - Avoid exposing server filesystem paths. - Apply safe
image-decoding practices and resource limits.

Initial supported formats in the product plan are PNG and JPEG.
Additional formats should be enabled only after validation.

### 7.3 Processing controls

-   Workers should access only the assets required for the assigned job.
-   Temporary processing files should be stored in controlled locations.
-   Temporary files should be cleaned up after processing according to
    policy.
-   Worker failures must not expose file contents or internal paths in
    user-facing errors.
-   Generated outputs must be linked to the correct organization, job
    and revision.
-   Processing tasks must not accept arbitrary filesystem paths from
    users.

### 7.4 Download controls

-   Require authorization before every download.
-   Use expiring signed links where appropriate.
-   Keep signed-link lifetimes limited to the shortest practical period.
-   Do not make source files or exports publicly accessible.
-   Record download events.
-   Avoid placing sensitive customer filenames or data in public URLs.
-   Re-check authorization before issuing a signed link.

------------------------------------------------------------------------

## 8. Encryption and Secrets

### 8.1 Encryption in transit

Use HTTPS/TLS for communication between: - Browser and web
application. - Web application and API. - API and database/cache
services where supported. - Workers and object storage. - Internal
services across deployment boundaries.

### 8.2 Encryption at rest

Use the encryption capabilities provided by the selected database and
object-storage infrastructure. Confirm the provider's configuration and
backup encryption before production customer data is stored.

### 8.3 Secrets management

-   Keep database passwords, storage credentials, API keys and signing
    secrets out of source code.
-   Use environment variables for local development.
-   Use a managed secret store or protected deployment secrets for
    production.
-   Keep a safe `.env.example` containing placeholders only.
-   Rotate credentials when exposure is suspected.
-   Restrict access to production secrets to authorized operators.
-   Never log secret values.

------------------------------------------------------------------------

## 9. Audit Logging and Traceability

The product blueprint requires audit events for: - Upload. - Download. -
Export. - Factory profile changes. - Approvals. - Permission changes.

The following additional event types are recommended for implementation.

### 9.1 Audit event catalogue

  -----------------------------------------------------------------------
  Event                               Important data to record
  ----------------------------------- -----------------------------------
  User invited                        Organization, inviter, invited
                                      account reference, timestamp

  Member removed                      Organization, affected member,
                                      actor, timestamp

  Role changed                        Member, old role, new role, actor,
                                      timestamp

  Artwork uploaded                    Organization, job, asset ID, actor,
                                      timestamp

  Artwork downloaded                  Organization, asset ID, actor,
                                      timestamp

  Export created                      Job, revision, export ID, format,
                                      actor, timestamp

  Export downloaded                   Export ID, actor, timestamp

  Factory profile changed             Profile ID, version, changed
                                      fields, actor, timestamp

  Revision submitted                  Revision ID, submitter, timestamp

  Revision approved/rejected          Revision ID, reviewer, decision,
                                      notes reference, timestamp

  Permission changed                  Target, permission change, actor,
                                      timestamp

  Security event                      Event category, outcome, timestamp,
                                      relevant request reference
  -----------------------------------------------------------------------

### 9.2 Audit record fields

Recommended fields: - Event ID. - Organization ID. - Actor user ID or
system actor. - Action/event type. - Resource type and resource ID. -
Timestamp. - Outcome. - Request/correlation ID. - Relevant metadata,
excluding secrets and unnecessary sensitive content.

### 9.3 Audit integrity

-   Ordinary users must not be able to edit or delete audit events.
-   Audit records should be access-controlled.
-   Sensitive audit data should be retained according to an approved
    policy.
-   Administrative access to audit records should itself be logged.
-   Do not store passwords, tokens, signed URLs or full artwork content
    in audit logs.

------------------------------------------------------------------------

## 10. Revision, Approval and Production Access

Textile Studio must support review notes, approval status and job
history.

### 10.1 Revision protection

-   Preserve the original uploaded artwork.
-   Keep saved revisions traceable.
-   Do not silently overwrite an approved revision.
-   Record who created and changed a revision.
-   Link exports to the exact revision from which they were generated.
-   Record production-critical setting changes.

### 10.2 Approval workflow

Proposed workflow:

``` mermaid
flowchart TD
    A[Draft revision] --> B[Submit for review]
    B --> C[Needs Review]
    C --> D{Reviewer decision}
    D -->|Approve| E[Approved revision]
    D -->|Reject| F[Changes Requested]
    F --> G[Designer or operator creates new revision]
    G --> B
    E --> H[Export permitted according to policy]
```

### 10.3 Approval rules

-   Only a user with Reviewer/Approver permission may approve or reject.
-   Approval must identify the exact revision.
-   Review notes and decision timestamps should be retained.
-   A later edit must create a new revision or otherwise invalidate the
    previous approval according to the defined workflow.
-   The system should not imply that software approval guarantees
    physical print quality.
-   Whether an approver may approve their own work must be a
    configurable policy or an explicit customer decision.

------------------------------------------------------------------------

## 11. Data Retention, Deletion, Backup and Recovery

The product blueprint requires retention, deletion, backup and recovery
policies to be defined. It does not prescribe exact durations. These
must be agreed before commercial launch.

### 11.1 Retention policy decisions

Define retention periods for: - Original artwork. - Derived working
images and plates. - Previews. - Export packages. - Project and revision
metadata. - Audit events. - Deleted-user records. - Backups.

Do not invent default retention periods and present them as
customer-approved policy.

### 11.2 Deletion workflow

A proposed deletion workflow:

1.  Verify that the requester has authority.
2.  Confirm the organization and resources affected.
3.  Mark the resource for deletion or enter a recovery window if such a
    policy is adopted.
4.  Prevent ordinary access during the deletion process as appropriate.
5.  Delete associated source and derived objects according to the
    approved policy.
6.  Handle related database records and references.
7.  Apply backup-expiry rules.
8.  Record the deletion action and outcome.
9.  Provide confirmation through the product's approved support/process
    channel.

The system must distinguish logical deletion from permanent deletion,
especially where backups are involved.

### 11.3 Backup and recovery

Before production launch, define: - Backup frequency. - Backup
encryption. - Backup access permissions. - Retention duration. -
Database recovery procedure. - Object-storage recovery/versioning
strategy. - Recovery objectives (RPO and RTO). - Restore-test
frequency. - Responsibility for initiating and validating recovery.

A backup is not proven usable until a restore test has succeeded.

### 11.4 Enterprise arrangements

Enterprise retention or deployment options may be offered only when
operationally and contractually supportable. Do not promise on-premises
deployment, custom retention or a service-level commitment before the
implementation and support model exists.

------------------------------------------------------------------------

## 12. AI and Customer Artwork Privacy

The product blueprint explicitly states that customer artwork must not
be used to train models unless the customer explicitly opts in under
clear terms.

Required controls: - AI training use is disabled by default for customer
artwork. - An opt-in must be explicit, informed and attributable to an
authorized customer representative. - Record the scope and date of the
opt-in. - Make the purpose clear: model training is distinct from
processing artwork to provide the requested product feature. - Do not
infer permission from uploading a file or using an AI-assisted
feature. - Provide a way to review or withdraw future-use permission,
subject to clearly documented technical and contractual limits. - Keep
customer data separated from general training datasets unless the
approved permission and data-handling process allows otherwise.

------------------------------------------------------------------------

## 13. Application and API Security Requirements

The following are recommended engineering controls that elaborate the
product blueprint.

### 13.1 API authorization

-   Apply authentication to all private endpoints.
-   Apply organization membership checks to all tenant-owned resources.
-   Apply role checks to sensitive operations.
-   Validate resource relationships server-side.
-   Use request schemas and input validation.
-   Return safe error messages.
-   Rate-limit sensitive endpoints such as login, upload and export
    creation.
-   Paginate list endpoints.
-   Use idempotency protection for operations that may be retried.

### 13.2 Common application risks

  -----------------------------------------------------------------------
  Risk                                Required mitigation
  ----------------------------------- -----------------------------------
  Broken access control               Server-side role and resource
                                      authorization

  Cross-tenant data exposure          Organization-scoped queries and
                                      storage checks

  Insecure direct object references   Verify ownership and permission for
                                      every resource ID

  Malicious or malformed uploads      Signature checks, format allowlist
                                      and resource limits

  Credential exposure                 Secret management and log redaction

  Session theft                       Secure cookies, TLS, expiry and
                                      revocation

  Excessive API requests              Rate limiting and resource quotas

  Unsafe error messages               Generic user-facing errors and
                                      protected internal logs

  Unauthorized export download        Authorization before issuing
                                      expiring download links

  Audit tampering                     Restrict audit modification and
                                      deletion
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 14. Security Monitoring and Incident Response

### 14.1 Events to monitor

-   Repeated failed login attempts.
-   Suspicious session activity.
-   Repeated authorization failures.
-   Unexpected cross-tenant resource access attempts.
-   Unusually high download/export activity.
-   Repeated upload failures or oversized uploads.
-   Changes to Owner/Admin roles.
-   Factory profile changes.
-   Unexpected access to production secrets or storage configuration.
-   Worker failures involving asset access.

### 14.2 Incident response outline

1.  Detect and record the suspected incident.
2.  Assess affected organizations, users and assets.
3.  Restrict or revoke compromised access.
4.  Preserve relevant logs and evidence.
5.  Contain the incident and prevent further access.
6.  Restore affected services or data where required.
7.  Determine whether customer notification or other action is required
    under applicable agreements and law.
8.  Document root cause and corrective actions.

A named incident owner, escalation path and customer communication
process must be established before production launch.

------------------------------------------------------------------------

## 15. Security Testing and Acceptance Criteria

### 15.1 Access-control tests

-   Designer cannot manage organization members.
-   Viewer cannot edit plates.
-   Reviewer can approve/reject only permitted revisions.
-   A user cannot approve a revision without the required role.
-   Removed members cannot access organization resources.
-   A user cannot change their own role through a direct API request.
-   API resource IDs cannot be used to access another tenant's data.

### 15.2 File-security tests

-   Unsupported file types are rejected.
-   Corrupt files fail safely.
-   Oversized files are rejected according to configured limits.
-   Original files remain unchanged after processing.
-   Private files cannot be downloaded without authorization.
-   Expired signed links no longer grant access.
-   Workers cannot access unrelated organization assets.

### 15.3 Audit tests

-   Required events are created for upload, download and export.
-   Profile changes and approvals create audit events.
-   Permission changes create audit events.
-   Audit records include actor, organization, action and timestamp.
-   Ordinary users cannot alter audit history.
-   Secrets and file contents are not written to logs.

### 15.4 Privacy tests

-   Artwork is private by default.
-   Customer artwork is not used for model training without explicit
    opt-in.
-   Retention and deletion behavior matches the approved policy.
-   Backup restoration is tested.
-   Cross-tenant isolation tests run in automated CI.

### 15.5 Minimum security readiness gate

Do not onboard real customer artwork for a commercial pilot until: 1.
Organization-level isolation has been tested. 2. Role-based
authorization is enforced by the backend. 3. Upload and download
controls are working. 4. Private storage is configured. 5. Audit events
exist for the required actions. 6. Retention, deletion, backup and
recovery policies are documented. 7. AI training use is disabled unless
explicit opt-in is implemented. 8. A basic incident-response owner and
process are established.

------------------------------------------------------------------------

## 16. Implementation Priorities

  -----------------------------------------------------------------------
  Priority                Security work           Target stage
  ----------------------- ----------------------- -----------------------
  P0                      Authentication and      Foundation
                          organization membership 

  P0                      Backend role-based      Foundation
                          authorization           

  P0                      Tenant-scoped database  Foundation
                          access                  

  P0                      Private source and      Upload/export
                          output storage          

  P0                      Secure upload           Upload
                          validation              

  P0                      Authorized downloads    Export
                          and expiring links      
                          where appropriate       

  P0                      Audit events for        Core workflow
                          upload, download,       
                          export, profile         
                          changes, approvals and  
                          permission changes      

  P0                      Immutable original      Core workflow
                          assets and approved     
                          revision protection     

  P0                      AI training disabled    Before customer data
                          without explicit opt-in processing

  P0                      Retention, deletion,    Before commercial pilot
                          backup and recovery     
                          policy decisions        

  P1                      MFA for privileged      SaaS hardening
                          accounts                

  P1                      Advanced security       SaaS hardening
                          monitoring and alerting 

  P1                      Automated security      Continuous
                          regression tests        

  P1                      Enterprise SSO and      Customer-driven
                          custom deployment       
                          options, if required    

  P2                      Advanced compliance     Future
                          reporting or            
                          certifications, if      
                          commercially required   
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 17. Open Security Decisions

These items must be decided before the corresponding production
capability is promised.

  -----------------------------------------------------------------------
  Decision                            Status
  ----------------------------------- -----------------------------------
  Authentication provider             OPEN

  Password-based login or external    OPEN
  identity provider                   

  MFA requirement and supported       OPEN
  methods                             

  Session lifetime and revocation     OPEN
  policy                              

  Exact permission scope for each     Proposed; customer validation
  role                                required

  Whether users may belong to         Product/engineering decision
  multiple organizations              

  Project-level sharing and           OPEN
  assignment rules                    

  Whether users can approve their own OPEN
  revisions                           

  Storage provider and encryption     OPEN
  configuration                       

  Signed download-link lifetime       OPEN

  Data retention periods              OPEN

  Permanent deletion and              OPEN
  backup-expiry process               

  Backup frequency, RPO and RTO       OPEN

  Audit retention period              OPEN

  AI training opt-in mechanism and    OPEN
  terms                               

  Incident escalation and customer    OPEN
  notification process                

  Enterprise SSO, private deployment  Customer-driven; supportability
  and custom retention                must be confirmed
  -----------------------------------------------------------------------

------------------------------------------------------------------------

## 18. Responsibilities

  -----------------------------------------------------------------------
  Role                                Security responsibility
  ----------------------------------- -----------------------------------
  Founder / Product Owner             Approve data-handling policy,
                                      customer commitments and risk
                                      decisions

  Backend Engineer                    Authentication, authorization,
                                      tenant isolation, secure APIs and
                                      audit events

  Frontend Engineer                   Secure session handling and
                                      permission-aware UI; never rely on
                                      UI-only controls

  Infrastructure / DevOps             TLS, secrets, storage policy,
                                      backups, monitoring and deployment
                                      access

  QA Engineer                         Access-control, cross-tenant,
                                      upload, download and regression
                                      tests

  Customer Workspace Admin            Manage organization membership and
                                      assign appropriate roles

  Customer Reviewer/Approver          Review and approve the correct
                                      revision under the customer's
                                      process
  -----------------------------------------------------------------------

A small team may combine responsibilities, but ownership must be
explicit.

------------------------------------------------------------------------

## 19. Definition of Security Readiness

Textile Studio's initial security design is ready for a controlled
customer pilot when: - Customer artwork and production settings are
treated as confidential assets. - Organization-level tenant isolation is
enforced and tested. - Role-based authorization is enforced by the
backend. - Uploads and downloads are private and access-controlled. -
Traffic is encrypted in transit. - Secure object-storage policies are
applied. - Expiring signed download links are used where appropriate. -
Required audit events are maintained. - Retention, deletion, backup and
recovery policies are defined. - AI training on customer artwork
requires explicit opt-in. - No customer's files, names, profiles or
outputs are exposed to another tenant.

This document defines a security target. Completion must be demonstrated
through implementation evidence, automated tests and operational
procedures---not by the presence of this document alone.

------------------------------------------------------------------------

## 20. Source and Assumption Notes

### Requirements taken directly from the Textile Studio Master Project Document, Version 1.0

The source blueprint's Section 15, "Security, Privacy and Customer
Data," specifies that Textile Studio must: - Treat artwork, designs,
palettes and production settings as confidential business assets. - Use
organization-level tenant isolation and role-based authorization. -
Encrypt traffic in transit and apply secure object-storage policies. -
Use expiring signed links for downloads where appropriate. - Define
retention, deletion, backup and recovery policies. - Not train models on
customer artwork unless the customer explicitly opts in under clear
terms. - Maintain audit events for upload, download, export, profile
changes, approvals and permission changes. - Offer enterprise retention
or deployment arrangements only when operationally and contractually
supportable. - Never expose one customer's files, names, profiles or
outputs to another tenant.

The source blueprint's team workflow section identifies Owner/Admin,
Designer, Prepress Operator, Reviewer/Approver and Viewer roles.

### Engineering recommendations added in this document

The detailed permission matrix, session controls, MFA recommendation,
API authorization sequence, audit-event fields, incident-response
outline, test cases and implementation priorities are proposed
engineering elaborations. They are not quoted or confirmed customer
policies.

Exact retention periods, authentication provider, MFA policy, session
duration, detailed role permissions, enterprise arrangements and
incident-notification process remain open decisions.

**Related artifacts:** - `Textile_Studio_PRD_v1.0.md` -
`Textile_Studio_Technical_Architecture_v1.0.md`

**Recommended next artifact:** Database Schema and API Specification,
including organization membership, role permissions, audit events and
secure asset-access flows.
