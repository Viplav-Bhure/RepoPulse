"""Analysis capacity, run creation, and pipeline option mapping."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.pipeline import PipelineOptions
from app.analyzer.static_rules import StaticThresholds
from app.database.models import AnalysisRun
from app.database.run_states import (
    RUN_STATUS_FAILED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
)

logger = logging.getLogger(__name__)


class _PipelineSettings(Protocol):
    TEMP_CLONE_DIR: Path | str
    STATIC_COMPLEXITY_THRESHOLD: int
    STATIC_FUNCTION_LOC_THRESHOLD: int
    STATIC_FILE_LOC_THRESHOLD: int
    STATIC_IMPORTS_THRESHOLD: int
    MAX_SOURCE_FILE_SIZE_BYTES: int
    MAX_REPO_SIZE_MB: int
    MAX_SOURCE_FILES: int
    ANALYSIS_TIMEOUT_SECONDS: int
    CLONE_TIMEOUT_SECONDS: int


_ACTIVE_RUN_INDEX = "uq_analysis_runs_active_repository"
_ANALYSIS_FAILED_CODE = "analysis_failed"
_ANALYSIS_FAILED_MESSAGE = "Repository analysis failed."
_CAPACITY_SLOT_TOKEN = object()

_capacity_initialization_lock = threading.Lock()


class AnalysisCapacity:
    """Thread-safe, process-local limit for analyses currently in flight."""

    def __init__(self, limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer.")
        self._limit = limit
        self._active = 0
        self._lock = threading.Lock()

    def try_acquire(self) -> CapacitySlot | None:
        """Acquire capacity without waiting, or return None when full."""
        with self._lock:
            if self._active >= self._limit:
                return None
            self._active += 1
        return CapacitySlot(self, _CAPACITY_SLOT_TOKEN)

    def _release(self) -> None:
        with self._lock:
            self._active -= 1


class CapacitySlot:
    """An idempotently releasable hold on one capacity unit."""

    def __init__(self, capacity: AnalysisCapacity, token: object) -> None:
        if token is not _CAPACITY_SLOT_TOKEN:
            raise TypeError("CapacitySlot instances must come from try_acquire().")
        self._capacity = capacity
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._capacity._release()


_analysis_capacity: AnalysisCapacity | None = None


class ActiveRunError(RuntimeError):
    """Raised when a repository already has a queued or running analysis."""


def get_analysis_capacity() -> AnalysisCapacity:
    """Return the process-wide capacity guard, loading settings on first use."""
    global _analysis_capacity
    if _analysis_capacity is None:
        with _capacity_initialization_lock:
            if _analysis_capacity is None:
                from app.config import settings

                _analysis_capacity = AnalysisCapacity(settings.MAX_CONCURRENT_ANALYSES)
    return _analysis_capacity


def create_queued_run(
    session_factory: sessionmaker[Session], repository_id: int
) -> int:
    """Insert a queued run, mapping only the active-run index violation."""
    try:
        with session_factory.begin() as database_session:
            run = AnalysisRun(
                repository_id=repository_id,
                status=RUN_STATUS_QUEUED,
            )
            database_session.add(run)
            database_session.flush()
            run_id = run.id
    except IntegrityError as error:
        if _is_active_run_violation(error):
            raise ActiveRunError from None
        raise
    return run_id


def fail_queued_run(session_factory: sessionmaker[Session], run_id: int) -> bool:
    """CAS a queued run to the fixed analysis-failed terminal state."""
    from app.database.run_lifecycle import RunStateConflict, transition_run_status

    try:
        transition_run_status(
            run_id,
            RUN_STATUS_QUEUED,
            RUN_STATUS_FAILED,
            session_factory=session_factory,
            error_code=_ANALYSIS_FAILED_CODE,
            error_message=_ANALYSIS_FAILED_MESSAGE,
        )
    except RunStateConflict:
        return False
    return True


def fail_active_run(session_factory: sessionmaker[Session], run_id: int) -> bool:
    """Best-effort CAS of a queued or running run to failed; never raises."""
    try:
        from app.database.run_lifecycle import (
            RunStateConflict,
            transition_run_status,
        )
    except Exception as error:
        logger.error(
            "analysis_fail_transition_failed",
            extra={"run_id": run_id, "exception_type": type(error).__name__},
        )
        return False

    for expected_status in (RUN_STATUS_RUNNING, RUN_STATUS_QUEUED):
        try:
            transition_run_status(
                run_id,
                expected_status,
                RUN_STATUS_FAILED,
                session_factory=session_factory,
                error_code=_ANALYSIS_FAILED_CODE,
                error_message=_ANALYSIS_FAILED_MESSAGE,
            )
        except RunStateConflict:
            continue
        except Exception as error:
            logger.error(
                "analysis_fail_transition_failed",
                extra={
                    "run_id": run_id,
                    "exception_type": type(error).__name__,
                },
            )
        else:
            return True
    return False


def pipeline_options_from_settings(settings: _PipelineSettings) -> PipelineOptions:
    """Map validated settings to the immutable pipeline options."""
    return PipelineOptions(
        workspace_root=Path(settings.TEMP_CLONE_DIR),
        thresholds=StaticThresholds(
            complexity=settings.STATIC_COMPLEXITY_THRESHOLD,
            function_loc=settings.STATIC_FUNCTION_LOC_THRESHOLD,
            file_loc=settings.STATIC_FILE_LOC_THRESHOLD,
            imports=settings.STATIC_IMPORTS_THRESHOLD,
        ),
        max_source_file_size_bytes=settings.MAX_SOURCE_FILE_SIZE_BYTES,
        max_repo_size_mb=settings.MAX_REPO_SIZE_MB,
        max_source_files=settings.MAX_SOURCE_FILES,
        analysis_timeout_seconds=settings.ANALYSIS_TIMEOUT_SECONDS,
        clone_timeout_seconds=settings.CLONE_TIMEOUT_SECONDS,
    )


def _is_active_run_violation(error: IntegrityError) -> bool:
    diagnostic = getattr(error.orig, "diag", None)
    return (
        getattr(diagnostic, "sqlstate", None) == "23505"
        and getattr(diagnostic, "constraint_name", None) == _ACTIVE_RUN_INDEX
    )
