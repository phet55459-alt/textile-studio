"""Recovery helpers for orphaned or timed-out background tasks."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.enums import (
    AuditAction,
    AuditActorType,
    AuditOutcome,
    ProcessingStatus,
    ProcessingTaskType,
)
from app.db.base import utcnow
from app.models.processing import ProcessingRun
from app.models.quality import Export
from app.services.audit import record_audit_event

_TASK_TIMEOUT_CODE = "TASK_TIMEOUT"
_TASK_TIMEOUT_MESSAGE = (
    "Background task timed out or was interrupted before completion. Retry when ready."
)
_PROCESS_INTERRUPTED_CODE = "PROCESS_INTERRUPTED"
_PROCESS_INTERRUPTED_MESSAGE = (
    "Background processing was interrupted by a server restart before completing. "
    "Retry when ready."
)

_TASK_AUDIT_FAILURE_ACTION: dict[ProcessingTaskType, AuditAction] = {
    ProcessingTaskType.ANALYZE_PALETTE: AuditAction.ANALYSIS_FAILED,
    ProcessingTaskType.GENERATE_SEPARATIONS: AuditAction.SEPARATION_FAILED,
    ProcessingTaskType.BUILD_EXPORT: AuditAction.EXPORT_CREATED,
}


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def reconcile_stale_tasks(
    db: Session,
    *,
    organization_id: uuid.UUID,
    timeout_seconds: int,
    job_id: uuid.UUID | None = None,
    task_type: ProcessingTaskType | None = None,
) -> int:
    """
    Transition queued/running tasks stuck past `timeout_seconds` into `FAILED` cleanly.

    Prevents orphaned background tasks after worker/server crashes from leaving jobs
    permanently un-retryable.
    """
    now = utcnow()
    cutoff = now - timedelta(seconds=max(1, int(timeout_seconds)))

    stmt = select(ProcessingRun).where(
        ProcessingRun.organization_id == organization_id,
        ProcessingRun.status.in_([ProcessingStatus.QUEUED, ProcessingStatus.RUNNING]),
    )
    if job_id is not None:
        stmt = stmt.where(ProcessingRun.job_id == job_id)
    if task_type is not None:
        stmt = stmt.where(ProcessingRun.task_type == task_type)

    active_runs = list(db.scalars(stmt).all())
    stale_runs: list[ProcessingRun] = []
    for run in active_runs:
        last_activity = (
            _as_utc(run.updated_at) or _as_utc(run.started_at) or _as_utc(run.created_at)
        )
        if last_activity is not None and last_activity <= cutoff:
            stale_runs.append(run)

    stale_run_ids = [run.id for run in stale_runs]
    changed = 0

    for run in stale_runs:
        run.status = ProcessingStatus.FAILED
        run.progress_stage = "failed"
        run.error_code = _TASK_TIMEOUT_CODE
        run.error_message = _TASK_TIMEOUT_MESSAGE
        run.completed_at = now
        changed += 1

        action = _TASK_AUDIT_FAILURE_ACTION.get(run.task_type)
        if action is not None:
            record_audit_event(
                db,
                organization_id=organization_id,
                actor_user_id=run.created_by_id,
                actor_type=AuditActorType.SYSTEM,
                action=action,
                entity_type="processing_run",
                entity_id=run.id,
                outcome=AuditOutcome.FAILURE,
                metadata={
                    "job_id": str(run.job_id),
                    "task_type": run.task_type.value,
                    "error_code": _TASK_TIMEOUT_CODE,
                },
            )

    if task_type in (None, ProcessingTaskType.BUILD_EXPORT):
        exp_stmt = select(Export).where(
            Export.organization_id == organization_id,
            Export.status.in_([ProcessingStatus.QUEUED, ProcessingStatus.RUNNING]),
        )
        if job_id is not None:
            exp_stmt = exp_stmt.where(Export.job_id == job_id)
        active_exports = list(db.scalars(exp_stmt).all())
        for exp in active_exports:
            linked_stale = (
                exp.processing_run_id is not None and exp.processing_run_id in stale_run_ids
            )
            last_exp_activity = _as_utc(exp.updated_at) or _as_utc(exp.created_at)
            orphan_stale = (
                exp.processing_run_id is None
                and last_exp_activity is not None
                and last_exp_activity <= cutoff
            )
            if not (linked_stale or orphan_stale):
                continue

            cfg = dict(exp.settings_json or {})
            cfg["deliverable"] = {
                "error_code": _TASK_TIMEOUT_CODE,
                "error_message": _TASK_TIMEOUT_MESSAGE,
            }
            exp.settings_json = cfg
            exp.status = ProcessingStatus.FAILED
            exp.completed_at = now
            changed += 1

    if changed > 0:
        db.commit()

    return changed


def reconcile_interrupted_tasks_on_startup(db: Session) -> int:
    """
    Fail any in-process QUEUED or RUNNING tasks orphaned by a previous server shutdown/crash.

    Because BackgroundTasks execute inside the API worker process, no queued or running
    record present at container boot can still have a live worker attached.
    """
    now = utcnow()
    changed = 0

    runs = list(
        db.scalars(
            select(ProcessingRun).where(
                ProcessingRun.status.in_([ProcessingStatus.QUEUED, ProcessingStatus.RUNNING])
            )
        ).all()
    )
    for run in runs:
        run.status = ProcessingStatus.FAILED
        run.progress_stage = "failed"
        run.error_code = _PROCESS_INTERRUPTED_CODE
        run.error_message = _PROCESS_INTERRUPTED_MESSAGE
        run.completed_at = now
        changed += 1
        action = _TASK_AUDIT_FAILURE_ACTION.get(run.task_type)
        if action is not None:
            record_audit_event(
                db,
                organization_id=run.organization_id,
                actor_user_id=run.created_by_id,
                actor_type=AuditActorType.SYSTEM,
                action=action,
                entity_type="processing_run",
                entity_id=run.id,
                outcome=AuditOutcome.FAILURE,
                metadata={
                    "job_id": str(run.job_id),
                    "task_type": run.task_type.value,
                    "error_code": _PROCESS_INTERRUPTED_CODE,
                },
            )

    exports = list(
        db.scalars(
            select(Export).where(
                Export.status.in_([ProcessingStatus.QUEUED, ProcessingStatus.RUNNING])
            )
        ).all()
    )
    for exp in exports:
        cfg = dict(exp.settings_json or {})
        cfg["deliverable"] = {
            "error_code": _PROCESS_INTERRUPTED_CODE,
            "error_message": _PROCESS_INTERRUPTED_MESSAGE,
        }
        exp.settings_json = cfg
        exp.status = ProcessingStatus.FAILED
        exp.completed_at = now
        changed += 1

    if changed > 0:
        db.commit()

    return changed
