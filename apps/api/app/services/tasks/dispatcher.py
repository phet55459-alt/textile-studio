"""Task dispatcher supporting FastAPI background execution and worker swaps (ADR-008)."""

from collections.abc import Callable
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.services.storage.backend import PrivateStorageBackend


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
        if background_tasks is not None:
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
