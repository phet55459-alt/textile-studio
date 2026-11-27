"""Validation and serialization schemas for preflight reports, exports, and approvals."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field

from app.core.enums import (
    ApprovalDecision,
    ExportFormat,
    PreflightStatus,
    ProcessingStatus,
)
from app.schemas.common import EntityReadMixin, StrictInputSchema


class PreflightCheckItem(StrictInputSchema):
    """Structured individual preflight check result."""

    check_id: str = Field(min_length=1, max_length=64)
    status: PreflightStatus
    message: str = Field(min_length=1, max_length=1000)
    plate_id: uuid.UUID | None = None
    recommended_action: str | None = Field(default=None, max_length=500)
    blocks_export: bool = False


class PreflightReportRead(EntityReadMixin):
    """Serialized preflight report attached to a revision."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    processing_run_id: uuid.UUID | None = None
    overall_status: PreflightStatus
    error_count: int
    warning_count: int
    has_blocking_errors: bool
    checks_json: dict[str, Any]
    report_asset_id: uuid.UUID | None = None
    created_by_id: uuid.UUID | None = None


class ExportCreate(StrictInputSchema):
    """Input schema for requesting an export package for a specific revision."""

    revision_id: uuid.UUID
    export_format: ExportFormat
    preflight_report_id: uuid.UUID | None = None
    settings_json: dict[str, Any] = Field(default_factory=dict)
    warning_acknowledged: bool = False


class ExportRead(EntityReadMixin):
    """Serialized export record (never leaks storage paths)."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_id: uuid.UUID
    preflight_report_id: uuid.UUID | None = None
    processing_run_id: uuid.UUID | None = None
    export_format: ExportFormat
    status: ProcessingStatus
    package_asset_id: uuid.UUID | None = None
    manifest_asset_id: uuid.UUID | None = None
    algorithm_version: str | None = None
    settings_json: dict[str, Any]
    warning_acknowledged: bool
    created_by_id: uuid.UUID | None = None
    completed_at: datetime | None = None


class ApprovalCreate(StrictInputSchema):
    """Input schema for recording a revision review decision."""

    revision_id: uuid.UUID
    decision: ApprovalDecision
    notes: str | None = Field(default=None, max_length=4000)


class ApprovalRead(EntityReadMixin):
    """Serialized revision approval record."""

    organization_id: uuid.UUID
    revision_id: uuid.UUID
    submitted_by_id: uuid.UUID | None = None
    reviewer_id: uuid.UUID | None = None
    decision: ApprovalDecision
    notes: str | None = None
    decided_at: datetime | None = None
