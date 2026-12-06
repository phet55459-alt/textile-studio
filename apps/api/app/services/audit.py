"""Audit event service enforcing non-leaky metadata persistence."""

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.enums import AuditAction, AuditActorType, AuditOutcome
from app.core.logging import redact_text, request_id_ctx
from app.models.audit import AuditEvent

_FORBIDDEN_AUDIT_KEYS = (
    "password",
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
)


def _sanitize_audit_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return _sanitize_audit_metadata(value)
    if isinstance(value, list):
        return [_sanitize_audit_value(item) for item in value]
    return value


def _sanitize_audit_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    if not metadata:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in metadata.items():
        lowered = key.lower()
        if any(marker in lowered for marker in _FORBIDDEN_AUDIT_KEYS):
            cleaned[key] = "[REDACTED]"
        else:
            cleaned[key] = _sanitize_audit_value(value)
    return cleaned


def record_audit_event(
    session: Session,
    *,
    organization_id: uuid.UUID,
    action: AuditAction,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    actor_user_id: uuid.UUID | None = None,
    actor_type: AuditActorType = AuditActorType.USER,
    outcome: AuditOutcome = AuditOutcome.SUCCESS,
    metadata: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append an immutable organization-scoped audit event."""
    event = AuditEvent(
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        outcome=outcome,
        request_id=request_id_ctx.get(),
        metadata_json=_sanitize_audit_metadata(metadata),
    )
    session.add(event)
    session.flush()
    return event
