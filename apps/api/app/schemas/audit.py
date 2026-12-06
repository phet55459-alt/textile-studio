"""Validation and serialization schemas for immutable audit events."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.core.enums import AuditAction, AuditActorType, AuditOutcome
from app.schemas.common import OrmReadSchema, StrictInputSchema

_FORBIDDEN_AUDIT_KEYS = frozenset(
    {
        "password",
        "password_hash",
        "secret",
        "token",
        "authorization",
        "cookie",
        "signed_url",
        "database_url",
        "storage_key",
        "local_storage_path",
        "api_key",
        "access_key",
        "secret_key",
        "private_key",
        "dsn",
        "artwork_bytes",
        "file_content",
        "pixel_data",
    }
)


def _check_nested_audit_value(value: Any) -> None:
    if isinstance(value, dict):
        _assert_safe_audit_metadata(value)
    elif isinstance(value, list):
        for item in value:
            _check_nested_audit_value(item)


def _assert_safe_audit_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    for key, value in metadata.items():
        lowered = key.lower()
        if any(forbidden in lowered for forbidden in _FORBIDDEN_AUDIT_KEYS):
            raise ValueError(f"Audit metadata cannot include sensitive key '{key}'.")
        _check_nested_audit_value(value)
    return metadata


class AuditEventCreate(StrictInputSchema):
    """Input schema for appending an organization audit event."""

    actor_type: AuditActorType = AuditActorType.USER
    action: AuditAction
    entity_type: str = Field(min_length=1, max_length=64)
    entity_id: uuid.UUID | None = None
    outcome: AuditOutcome = AuditOutcome.SUCCESS
    request_id: str | None = Field(default=None, max_length=128)
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata_json")
    @classmethod
    def check_no_sensitive_keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _assert_safe_audit_metadata(value)


class AuditEventRead(OrmReadSchema):
    """Serialized immutable audit record."""

    id: uuid.UUID
    organization_id: uuid.UUID
    actor_user_id: uuid.UUID | None = None
    actor_name: str | None = None
    actor_email: str | None = None
    actor_type: AuditActorType
    action: AuditAction
    entity_type: str
    entity_id: uuid.UUID | None = None
    outcome: AuditOutcome
    request_id: str | None = None
    metadata_json: dict[str, Any]
    created_at: datetime


class PaginatedAuditEventsResponse(BaseModel):
    """Filtered, paginated immutable organization audit log response."""

    items: list[AuditEventRead]
    total: int
    page: int
    page_size: int
    total_pages: int
    available_actions: list[str]
    available_entity_types: list[str]
