"""Centralized domain enums and baseline RBAC role-permission mapping."""

from enum import StrEnum


class OrganizationStatus(StrEnum):
    """Lifecycle state of an organization workspace."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


class AuthProvider(StrEnum):
    """Identity authentication provider for a user account."""

    LOCAL = "local"
    OIDC = "oidc"
    SUPABASE = "supabase"


class InvitationStatus(StrEnum):
    """Lifecycle status for an organization membership invitation."""

    PENDING = "pending"
    ACCEPTED = "accepted"
    REVOKED = "revoked"
    EXPIRED = "expired"


class OrgRole(StrEnum):
    """Organization-scoped member roles (Security & Access Control §4.2)."""

    OWNER_ADMIN = "owner_admin"
    DESIGNER = "designer"
    PREPRESS_OPERATOR = "prepress_operator"
    REVIEWER_APPROVER = "reviewer_approver"
    VIEWER = "viewer"


class MembershipStatus(StrEnum):
    """Membership lifecycle within an organization."""

    INVITED = "invited"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    REMOVED = "removed"


class PermissionCode(StrEnum):
    """Granular capability codes derived from Security & Access Control §4.4."""

    ORG_DASHBOARD_VIEW = "org:dashboard:view"
    PROJECT_VIEW = "project:view"
    PROJECT_CREATE = "project:create"
    PROJECT_UPDATE = "project:update"
    ARTWORK_UPLOAD = "artwork:upload"
    ARTWORK_VIEW = "artwork:view"
    ANALYSIS_RUN = "analysis:run"
    SEPARATION_GENERATE = "separation:generate"
    PLATE_EDIT = "plate:edit"
    REVISION_SAVE = "revision:save"
    PREFLIGHT_RUN = "preflight:run"
    REVISION_SUBMIT_REVIEW = "revision:submit_review"
    REVIEW_COMMENT = "review:comment"
    REVIEW_DECIDE = "review:decide"
    EXPORT_CREATE = "export:create"
    EXPORT_DOWNLOAD = "export:download"
    PROFILE_MANAGE = "profile:manage"
    MEMBER_MANAGE = "member:manage"
    ROLE_MANAGE = "role:manage"
    AUDIT_VIEW = "audit:view"
    ORG_SETTINGS_MANAGE = "org:settings:manage"


# Baseline proposed permission mapping (Security §4.4). Exact scoped project rules
# and customer overrides remain configurable once pilot policy is confirmed.
ROLE_PERMISSION_MATRIX: dict[OrgRole, tuple[PermissionCode, ...]] = {
    OrgRole.OWNER_ADMIN: tuple(PermissionCode),
    OrgRole.DESIGNER: (
        PermissionCode.ORG_DASHBOARD_VIEW,
        PermissionCode.PROJECT_VIEW,
        PermissionCode.PROJECT_CREATE,
        PermissionCode.PROJECT_UPDATE,
        PermissionCode.ARTWORK_UPLOAD,
        PermissionCode.ARTWORK_VIEW,
        PermissionCode.ANALYSIS_RUN,
        PermissionCode.SEPARATION_GENERATE,
        PermissionCode.PLATE_EDIT,
        PermissionCode.REVISION_SAVE,
        PermissionCode.PREFLIGHT_RUN,
        PermissionCode.REVISION_SUBMIT_REVIEW,
        PermissionCode.REVIEW_COMMENT,
        PermissionCode.EXPORT_CREATE,
        PermissionCode.EXPORT_DOWNLOAD,
    ),
    OrgRole.PREPRESS_OPERATOR: (
        PermissionCode.ORG_DASHBOARD_VIEW,
        PermissionCode.PROJECT_VIEW,
        PermissionCode.PROJECT_CREATE,
        PermissionCode.PROJECT_UPDATE,
        PermissionCode.ARTWORK_UPLOAD,
        PermissionCode.ARTWORK_VIEW,
        PermissionCode.ANALYSIS_RUN,
        PermissionCode.SEPARATION_GENERATE,
        PermissionCode.PLATE_EDIT,
        PermissionCode.REVISION_SAVE,
        PermissionCode.PREFLIGHT_RUN,
        PermissionCode.REVISION_SUBMIT_REVIEW,
        PermissionCode.REVIEW_COMMENT,
        PermissionCode.EXPORT_CREATE,
        PermissionCode.EXPORT_DOWNLOAD,
        PermissionCode.PROFILE_MANAGE,
    ),
    OrgRole.REVIEWER_APPROVER: (
        PermissionCode.ORG_DASHBOARD_VIEW,
        PermissionCode.PROJECT_VIEW,
        PermissionCode.ARTWORK_VIEW,
        PermissionCode.PREFLIGHT_RUN,
        PermissionCode.REVIEW_COMMENT,
        PermissionCode.REVIEW_DECIDE,
        PermissionCode.EXPORT_CREATE,
        PermissionCode.EXPORT_DOWNLOAD,
    ),
    OrgRole.VIEWER: (
        PermissionCode.ORG_DASHBOARD_VIEW,
        PermissionCode.PROJECT_VIEW,
        PermissionCode.ARTWORK_VIEW,
        PermissionCode.EXPORT_DOWNLOAD,
    ),
}

ROLE_DISPLAY_METADATA: dict[OrgRole, tuple[str, str]] = {
    OrgRole.OWNER_ADMIN: (
        "Owner / Admin",
        "Manage workspace settings, members, roles, and organization resources.",
    ),
    OrgRole.DESIGNER: (
        "Designer",
        "Create jobs, upload artwork, analyze palettes, and prepare editable separations.",
    ),
    OrgRole.PREPRESS_OPERATOR: (
        "Prepress Operator",
        "Inspect and correct plates, run preflight checks, and prepare export packages.",
    ),
    OrgRole.REVIEWER_APPROVER: (
        "Reviewer / Approver",
        "Review submitted revisions, add notes, and approve or request changes.",
    ),
    OrgRole.VIEWER: (
        "Viewer",
        "Read-only access to permitted projects, previews, and approved outputs.",
    ),
}


class ProjectStatus(StrEnum):
    """Lifecycle status for a project."""

    ACTIVE = "active"
    ARCHIVED = "archived"


class WorkflowType(StrEnum):
    """Separation workflow type (Master Blueprint §4, Frontend Spec §7.5)."""

    COLOUR_LAYERS = "colour_layers"
    SPOT_CHANNELS = "spot_channels"
    PRODUCTION_PROFILE = "production_profile"


class JobStatus(StrEnum):
    """Production job lifecycle (SRS §8.1 / FR-PROJ-007)."""

    DRAFT = "draft"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    EXPORTED = "exported"
    ARCHIVED = "archived"


class AssetType(StrEnum):
    """Role of an asset stored in private object storage."""

    SOURCE_ORIGINAL = "source_original"
    SOURCE_PREVIEW = "source_preview"
    WORKING_NORMALIZED = "working_normalized"
    PLATE_MASK = "plate_mask"
    COMPOSITE_PREVIEW = "composite_preview"
    EDIT_SNAPSHOT = "edit_snapshot"
    EXPORT_PACKAGE = "export_package"
    EXPORT_MANIFEST = "export_manifest"
    PREFLIGHT_ARTIFACT = "preflight_artifact"


class PreviewStatus(StrEnum):
    """Preview/thumbnail derivation status for uploaded source artwork."""

    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
    NOT_APPLICABLE = "not_applicable"


class StorageBackendType(StrEnum):
    """Configured storage adapter kind."""

    LOCAL = "local"
    S3 = "s3"


class RevisionStatus(StrEnum):
    """Revision review and mutability lifecycle."""

    DRAFT = "draft"
    NEEDS_REVIEW = "needs_review"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    ARCHIVED = "archived"


class ProcessingTaskType(StrEnum):
    """Asynchronous background processing tasks (TAD §13.3)."""

    INSPECT_ARTWORK = "inspect_artwork"
    ANALYZE_PALETTE = "analyze_palette"
    GENERATE_SEPARATIONS = "generate_separations"
    CREATE_PREVIEW = "create_preview"
    RUN_PREFLIGHT = "run_preflight"
    BUILD_EXPORT = "build_export"


class ProcessingStatus(StrEnum):
    """Background task / export execution status (SRS §8.2, TAD §13.1)."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AnalysisMode(StrEnum):
    """Explicit separation colour extraction mode (SRS §4.4)."""

    EXACT = "exact"
    QUANTIZED = "quantized"


class MaskRepresentation(StrEnum):
    """Plate mask encoding representation (TAD §7.4)."""

    BINARY = "binary"
    GRAYSCALE = "grayscale"


class EditOperationType(StrEnum):
    """Authoritative separation editor operation types (TAD §8.2, §8.4)."""

    BRUSH = "brush"
    ERASE = "erase"
    FILL = "fill"
    SELECT_REGION = "select_region"
    MERGE_PLATES = "merge_plates"
    SPLIT_PLATE = "split_plate"
    RECOLOUR_REGION = "recolour_region"
    RENAME_PLATE = "rename_plate"
    UPDATE_SWATCH = "update_swatch"
    VISIBILITY_CHANGE = "visibility_change"
    MORPHOLOGY = "morphology"
    LASSO = "lasso"
    CLEANUP = "cleanup"
    SMOOTH = "smooth"


class PreflightStatus(StrEnum):
    """Severity and overall outcome for preflight checks (TAD §9.2)."""

    PASS = "pass"
    WARNING = "warning"
    ERROR = "error"


class ExportFormat(StrEnum):
    """Export target package/asset formats (SRS §4.8, FR-EXP-012)."""

    PNG_PLATES = "png_plates"
    TIFF_PLATES = "tiff_plates"
    PSD_LAYERED = "psd_layered"
    PSD_MULTICHANNEL = "psd_multichannel"
    ZIP_BUNDLE = "zip_bundle"
    JSON_MANIFEST = "json_manifest"
    CSV_MANIFEST = "csv_manifest"
    COMPOSITE_PREVIEW = "composite_preview"


class ApprovalDecision(StrEnum):
    """Review decision recorded on a specific revision."""

    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"


class AuditActorType(StrEnum):
    """Originator category for an audit record."""

    USER = "user"
    SYSTEM = "system"
    WORKER = "worker"


class AuditOutcome(StrEnum):
    """Result of an audited action."""

    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"


class AuditAction(StrEnum):
    """Audit event catalogue (Security & Access Control §9.1 + workspace activity)."""

    USER_INVITED = "user_invited"
    MEMBER_REMOVED = "member_removed"
    ROLE_CHANGED = "role_changed"
    PROJECT_CREATED = "project_created"
    PROJECT_UPDATED = "project_updated"
    PROJECT_ARCHIVED = "project_archived"
    PROJECT_RESTORED = "project_restored"
    PROJECT_DELETED = "project_deleted"
    JOB_CREATED = "job_created"
    JOB_UPDATED = "job_updated"
    JOB_STATUS_CHANGED = "job_status_changed"
    JOB_DELETED = "job_deleted"
    ARTWORK_UPLOADED = "artwork_uploaded"
    ARTWORK_REPLACED = "artwork_replaced"
    ARTWORK_REMOVED = "artwork_removed"
    ARTWORK_PREVIEW_REGENERATED = "artwork_preview_regenerated"
    ANALYSIS_STARTED = "analysis_started"
    ANALYSIS_SUCCEEDED = "analysis_succeeded"
    ANALYSIS_FAILED = "analysis_failed"
    PALETTE_UPDATED = "palette_updated"
    PALETTE_MERGED = "palette_merged"
    SEPARATION_STARTED = "separation_started"
    SEPARATION_SUCCEEDED = "separation_succeeded"
    SEPARATION_FAILED = "separation_failed"
    SEPARATION_CANCELLED = "separation_cancelled"
    PLATE_UPDATED = "plate_updated"
    PLATE_EDITED = "plate_edited"
    EDIT_UNDONE = "edit_undone"
    EDIT_REDONE = "edit_redone"
    REVISION_SAVED = "revision_saved"
    REVISION_DISCARDED = "revision_discarded"
    REVISION_RESTORED = "revision_restored"
    PREFLIGHT_RUN = "preflight_run"
    ARTWORK_DOWNLOADED = "artwork_downloaded"
    EXPORT_CREATED = "export_created"
    EXPORT_DOWNLOADED = "export_downloaded"
    FACTORY_PROFILE_CHANGED = "factory_profile_changed"
    REVISION_SUBMITTED = "revision_submitted"
    REVISION_APPROVED = "revision_approved"
    REVISION_REJECTED = "revision_rejected"
    PERMISSION_CHANGED = "permission_changed"
    SETTINGS_CHANGED = "settings_changed"
    SECURITY_EVENT = "security_event"
