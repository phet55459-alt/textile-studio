"""Dedicated PostgreSQL-backed background worker for Textile Studio.

Run as a separate container/process (e.g. Railway `textile-studio-worker`) so heavy
300/600/1200 dpi separations and PSD/TIFF exports can never OOM-kill or stall the web API:

    python -m app.worker

Set `TASK_EXECUTION_MODE=worker` on BOTH the API service and the worker service.
Uses `SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL (no Redis required).
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import uuid
from typing import Any

from sqlalchemy import CursorResult, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.deployment import assert_deployment_settings_valid
from app.core.enums import ProcessingStatus, ProcessingTaskType
from app.core.logging import configure_logging
from app.core.monitoring import init_sentry, report_worker_exception, trim_process_memory
from app.db.base import utcnow
from app.db.session import build_session_factory, get_cached_engine
from app.models.processing import ProcessingRun
from app.models.quality import Export
from app.services.storage.backend import PrivateStorageBackend, get_storage_backend
from app.services.workspace.analysis_service import execute_analysis_run
from app.services.workspace.export_service import execute_export_run
from app.services.workspace.separation_service import execute_separation_run

logger = logging.getLogger(__name__)


def claim_next_queued_run(
    session_factory: sessionmaker[Session],
) -> tuple[uuid.UUID, ProcessingTaskType] | None:
    """Atomically claim the oldest QUEUED processing run without blocking sibling workers."""
    with session_factory() as db:
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            stmt = (
                select(ProcessingRun.id, ProcessingRun.task_type)
                .where(ProcessingRun.status == ProcessingStatus.QUEUED)
                .order_by(ProcessingRun.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            row = db.execute(stmt).first()
            if row is None:
                return None
            run_id, task_type = row[0], row[1]
            now = utcnow()
            db.execute(
                update(ProcessingRun)
                .where(ProcessingRun.id == run_id)
                .values(
                    status=ProcessingStatus.RUNNING,
                    started_at=now,
                    updated_at=now,
                    progress_stage="claimed_by_worker",
                )
            )
            if task_type == ProcessingTaskType.BUILD_EXPORT:
                db.execute(
                    update(Export)
                    .where(
                        Export.processing_run_id == run_id,
                        Export.status == ProcessingStatus.QUEUED,
                    )
                    .values(status=ProcessingStatus.RUNNING, updated_at=now)
                )
            db.commit()
            return run_id, task_type

        # Fallback for SQLite unit tests (single-statement conditional UPDATE).
        candidate = db.execute(
            select(ProcessingRun.id, ProcessingRun.task_type)
            .where(ProcessingRun.status == ProcessingStatus.QUEUED)
            .order_by(ProcessingRun.created_at.asc())
            .limit(1)
        ).first()
        if candidate is None:
            return None
        run_id, task_type = candidate[0], candidate[1]
        now = utcnow()
        res: CursorResult[Any] = db.execute(  # type: ignore[assignment]
            update(ProcessingRun)
            .where(
                ProcessingRun.id == run_id,
                ProcessingRun.status == ProcessingStatus.QUEUED,
            )
            .values(
                status=ProcessingStatus.RUNNING,
                started_at=now,
                updated_at=now,
                progress_stage="claimed_by_worker",
            )
        )
        if not res.rowcount:
            db.rollback()
            return None
        if task_type == ProcessingTaskType.BUILD_EXPORT:
            db.execute(
                update(Export)
                .where(
                    Export.processing_run_id == run_id,
                    Export.status == ProcessingStatus.QUEUED,
                )
                .values(status=ProcessingStatus.RUNNING, updated_at=now)
            )
        db.commit()
        return run_id, task_type


def _start_heartbeat_thread(
    session_factory: sessionmaker[Session],
    *,
    run_id: uuid.UUID,
    interval_seconds: float,
    stop_flag: threading.Event,
) -> threading.Thread:
    def _beat() -> None:
        while not stop_flag.wait(interval_seconds):
            try:
                with session_factory() as db:
                    db.execute(
                        update(ProcessingRun)
                        .where(
                            ProcessingRun.id == run_id,
                            ProcessingRun.status == ProcessingStatus.RUNNING,
                        )
                        .values(updated_at=utcnow())
                    )
                    db.commit()
            except Exception:
                logger.warning("Worker heartbeat failed for run %s", run_id, exc_info=False)

    t = threading.Thread(target=_beat, name=f"ts-heartbeat-{run_id}", daemon=True)
    t.start()
    return t


def _execute_claimed_run(
    *,
    run_id: uuid.UUID,
    task_type: ProcessingTaskType,
    session_factory: sessionmaker[Session],
    settings: Settings,
    storage: PrivateStorageBackend,
) -> None:
    stop_hb = threading.Event()
    hb = _start_heartbeat_thread(
        session_factory,
        run_id=run_id,
        interval_seconds=settings.worker_heartbeat_interval_seconds,
        stop_flag=stop_hb,
    )
    try:
        logger.info("Worker executing %s run %s", task_type.value, run_id)
        if task_type == ProcessingTaskType.ANALYZE_PALETTE:
            execute_analysis_run(
                run_id=run_id,
                session_factory=session_factory,
                settings=settings,
                storage=storage,
            )
        elif task_type == ProcessingTaskType.GENERATE_SEPARATIONS:
            execute_separation_run(
                run_id=run_id,
                session_factory=session_factory,
                settings=settings,
                storage=storage,
            )
        elif task_type == ProcessingTaskType.BUILD_EXPORT:
            execute_export_run(
                run_id=run_id,
                session_factory=session_factory,
                settings=settings,
                storage=storage,
            )
        else:
            logger.error("Unsupported task_type=%s for run %s", task_type, run_id)
    except Exception as exc:
        logger.exception("Unhandled worker error for %s run %s", task_type.value, run_id)
        report_worker_exception(
            exc=exc,
            stage=f"worker_dispatch:{task_type.value}",
            run_id=run_id,
            settings=settings,
            error_code="WORKER_DISPATCH_FAILED",
        )
    finally:
        stop_hb.set()
        hb.join(timeout=2.0)
        trim_process_memory()


def run_worker_once(
    *,
    session_factory: sessionmaker[Session],
    settings: Settings,
    storage: PrivateStorageBackend,
) -> bool:
    """Claim and process at most one queued run. Returns True if a job was executed."""
    claimed = claim_next_queued_run(session_factory)
    if claimed is None:
        return False
    run_id, task_type = claimed
    _execute_claimed_run(
        run_id=run_id,
        task_type=task_type,
        session_factory=session_factory,
        settings=settings,
        storage=storage,
    )
    return True


def run_worker_loop(
    settings_override: Settings | None = None,
    *,
    once: bool = False,
) -> int:
    """Run the dedicated worker polling loop until SIGTERM/SIGINT (or once=True)."""
    settings = settings_override or get_settings()
    configure_logging(level=settings.log_level, log_format=settings.log_format)
    init_sentry(settings)
    if settings.app_env != "test":
        report = assert_deployment_settings_valid(settings)
        for warning in report.warnings:
            logger.warning("Worker deployment config notice: %s", warning)

    if not settings.database_url or not settings.database_url.strip():
        logger.error("DATABASE_URL is required for textile-studio-worker.")
        return 1

    engine = get_cached_engine(settings.database_url.strip())
    session_factory = build_session_factory(engine)
    storage = get_storage_backend(settings)

    stop_event = threading.Event()

    def _handle_stop(signum: int, _frame: Any) -> None:
        logger.info("Received signal %s; shutting down worker after current job.", signum)
        stop_event.set()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)

    logger.info(
        "Started Textile Studio worker (env=%s, mode=%s, poll=%.2fs, mem_budget=%dMB).",
        settings.app_env,
        settings.task_execution_mode,
        settings.worker_poll_interval_seconds,
        settings.export_worker_memory_mb,
    )

    processed = 0
    while not stop_event.is_set():
        try:
            did_work = run_worker_once(
                session_factory=session_factory,
                settings=settings,
                storage=storage,
            )
            if did_work:
                processed += 1
                if once:
                    break
                continue
        except Exception:
            logger.exception("Worker poll iteration failed; retrying after delay.")
        if once:
            break
        stop_event.wait(settings.worker_poll_interval_seconds)

    logger.info("Textile Studio worker stopped cleanly (processed=%d).", processed)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Textile Studio background processing worker")
    parser.add_argument("--once", action="store_true", help="Process at most one job and exit")
    args = parser.parse_args()
    raise SystemExit(run_worker_loop(once=args.once))


if __name__ == "__main__":
    main()
