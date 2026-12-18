"""Task dispatcher supporting FastAPI background execution and worker swaps (ADR-008)."""

import gc
import threading
from collections.abc import Callable
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.services.storage.backend import PrivateStorageBackend

_SEMAPHORE_LOCK = threading.Lock()
_SEMAPHORES: dict[int, threading.Semaphore] = {}


def _get_concurrency_semaphore(limit: int) -> threading.Semaphore:
    with _SEMAPHORE_LOCK:
        sem = _SEMAPHORES.get(limit)
        if sem is None:
            sem = threading.Semaphore(limit)
            _SEMAPHORES[limit] = sem
        return sem


def _run_bounded(
    limit: int,
    runner: Callable[..., Any],
    **kwargs: Any,
) -> None:
    sem = _get_concurrency_semaphore(limit)
    with sem:
        try:
            runner(**kwargs)
        finally:
            gc.collect()


class TaskDispatcher:
    """Schedules asynchronous CPU tasks off the request response path."""

    def _dispatch_run(
        self,
        background_tasks: BackgroundTasks | None,
        runner: Callable[..., Any],
        *,
        run_id: Any,
        db_bind: Engine | Connection,
        settings: Settings,
        storage: PrivateStorageBackend,
    ) -> None:
        session_factory = sessionmaker(bind=db_bind, autoflush=False, expire_on_commit=False)
        if settings.task_execution_mode == "worker" and background_tasks is not None:
            # Dedicated `python -m app.worker` polls the durably committed QUEUED row.
            return
        if background_tasks is not None:
            limit = settings.max_concurrent_background_tasks
            if limit > 0:
                background_tasks.add_task(
                    _run_bounded,
                    limit,
                    runner,
                    run_id=run_id,
                    session_factory=session_factory,
                    settings=settings,
                    storage=storage,
                )
            else:
                background_tasks.add_task(
                    runner,
                    run_id=run_id,
                    session_factory=session_factory,
                    settings=settings,
                    storage=storage,
                )
        else:
            runner(
                run_id=run_id,
                session_factory=session_factory,
                settings=settings,
                storage=storage,
            )

    def dispatch_analysis_run(
        self,
        background_tasks: BackgroundTasks | None,
        runner: Callable[..., Any],
        *,
        run_id: Any,
        db_bind: Engine | Connection,
        settings: Settings,
        storage: PrivateStorageBackend,
    ) -> None:
        self._dispatch_run(
            background_tasks,
            runner,
            run_id=run_id,
            db_bind=db_bind,
            settings=settings,
            storage=storage,
        )

    def dispatch_separation_run(
        self,
        background_tasks: BackgroundTasks | None,
        runner: Callable[..., Any],
        *,
        run_id: Any,
        db_bind: Engine | Connection,
        settings: Settings,
        storage: PrivateStorageBackend,
    ) -> None:
        self._dispatch_run(
            background_tasks,
            runner,
            run_id=run_id,
            db_bind=db_bind,
            settings=settings,
            storage=storage,
        )

    def dispatch_export_run(
        self,
        background_tasks: BackgroundTasks | None,
        runner: Callable[..., Any],
        *,
        run_id: Any,
        db_bind: Engine | Connection,
        settings: Settings,
        storage: PrivateStorageBackend,
    ) -> None:
        self._dispatch_run(
            background_tasks,
            runner,
            run_id=run_id,
            db_bind=db_bind,
            settings=settings,
            storage=storage,
        )


def get_task_dispatcher() -> TaskDispatcher:
    """FastAPI dependency returning the active background task dispatcher."""
    return TaskDispatcher()
