"""Pydantic validation and serialization schemas for Phase 12 revision history & restoration."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.enums import ExportFormat, PreflightStatus, ProcessingStatus, RevisionStatus
from app.schemas.common import EntityReadMixin, StrictInputSchema
from app.schemas.quality import ExportRead, PreflightReportRead
from app.schemas.separation import EditOperationRead, PlateRead
from app.schemas.workspace import ActivityEventRead, ArtworkAssetRead, UserSummaryRead


class RevisionPaletteSummaryRead(BaseModel):
    """Sanitized palette snapshot summary linked to a revision."""

    id: uuid.UUID
    name: str
    analysis_mode: str
    is_confirmed: bool
    colour_count: int
    algorithm_version: str


class RevisionHistoryItemRead(EntityReadMixin):
    """Complete non-leaky revision metadata item for history timelines (`SRS FR-REV-001..007`)."""

    organization_id: uuid.UUID
    job_id: uuid.UUID
    revision_number: int
    parent_revision_id: uuid.UUID | None = None
    source_asset_id: uuid.UUID | None = None
    source_filename: str | None = None
    source_checksum_sha256: str | None = None
    palette_id: uuid.UUID | None = None
    separation_set_id: uuid.UUID | None = None
    status: RevisionStatus
    algorithm_name: str | None = None
    algorithm_version: str | None = None
    settings_json: dict[str, Any]
    change_type: str
    change_summary: str
    notes: str | None = None
    is_locked: bool
    is_current: bool
    is_latest: bool
    is_working_draft: bool
    has_unsaved_edits: bool
    can_restore: bool
    created_by: UserSummaryRead | None = None
    approved_by: UserSummaryRead | None = None
    approved_at: datetime | None = None
    plate_count: int = 0
    edit_operation_count: int = 0
    preflight_count: int = 0
    latest_preflight_status: PreflightStatus | None = None
    export_count: int = 0
    latest_export_format: ExportFormat | None = None
    latest_export_status: ProcessingStatus | None = None


class RevisionDetailRead(BaseModel):
    """Deep inspection view of one saved revision and all linked artifacts."""

    revision: RevisionHistoryItemRead
    source_asset: ArtworkAssetRead | None = None
    palette: RevisionPaletteSummaryRead | None = None
    separation_set_id: uuid.UUID | None = None
    canvas_width: int | None = None
    canvas_height: int | None = None
    plates: list[PlateRead] = Field(default_factory=list)
    edit_operations: list[EditOperationRead] = Field(default_factory=list)
    preflight_reports: list[PreflightReportRead] = Field(default_factory=list)
    exports: list[ExportRead] = Field(default_factory=list)
    activity_events: list[ActivityEventRead] = Field(default_factory=list)


class JobRevisionsStateRead(BaseModel):
    """Ordered job revision history timeline state (`SRS FR-REV-004`)."""

    job_id: uuid.UUID
    current_revision_id: uuid.UUID | None = None
    latest_revision_id: uuid.UUID | None = None
    has_working_draft: bool = False
    revisions: list[RevisionHistoryItemRead] = Field(default_factory=list)


class RevisionRestoreRequest(StrictInputSchema):
    """Optional note when restoring a historical revision as a fresh sequential revision."""

    notes: str | None = Field(default=None, max_length=4000)


class RevisionRestoreResponse(BaseModel):
    """Result of non-destructive revision restoration (`SRS FR-REV-004..006`)."""

    restored_revision: RevisionHistoryItemRead
    source_revision_id: uuid.UUID
    source_revision_number: int
    revisions_state: JobRevisionsStateRead
