"""Analysis capacity, run creation, and background pipeline execution."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.pipeline import (
    Clone,
    PipelineOptions,
    PipelineRepository,
    PipelineResult,
    Precheck,
    WorkspaceCleanup,
    WorkspaceCreate,
    run_pipeline,
)
from app.analyzer.static_rules import StaticThresholds
from app.database.models import AnalysisRun, Repository
from app.database.run_states import (
    RUN_STATUS_FAILED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
)
from app.github.client import GITHUB_USERNAME_PATTERN
from app.github.clone import (
    REPOSITORY_NAME_PATTERN,
    CloneTarget,
    clone_repository,
    get_clone_target,
)
from app.github.workspace import cleanup_run_dir, create_run_dir, read_source_file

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
    GITHUB_PUBLIC_API_TOKEN: str


_ACTIVE_RUN_INDEX = "uq_analysis_runs_active_repository"
_ANALYSIS_FAILED_CODE = "analysis_failed"
_ANALYSIS_FAILED_MESSAGE = "Repository analysis failed."
_CAPACITY_SLOT_TOKEN = object()

_capacity_initialization_lock = threading.Lock()

Clock = Callable[[], float]
Sleep = Callable[[float], None]
SourceReader = Callable[[Path, str, int], bytes]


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


@dataclass(frozen=True, slots=True)
class AnalysisDependencies:
    session_factory: sessionmaker[Session]
    options: PipelineOptions
    precheck: Precheck
    clone: Clone
    workspace_create: WorkspaceCreate
    workspace_cleanup: WorkspaceCleanup
    read_source_file: SourceReader
    clock: Clock = time.monotonic
    sleep: Sleep = time.sleep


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


def build_production_dependencies(
    *,
    settings_override: _PipelineSettings | None = None,
    session_factory_override: sessionmaker[Session] | None = None,
) -> AnalysisDependencies:
    """Lazily build production collaborators; overrides support isolated tests."""
    if settings_override is None:
        from app.config import settings

        selected_settings = settings
    else:
        selected_settings = settings_override

    if session_factory_override is None:
        from app.database.session import SessionLocal

        selected_session_factory = SessionLocal
    else:
        selected_session_factory = session_factory_override

    access_token = selected_settings.GITHUB_PUBLIC_API_TOKEN

    def precheck(
        repository: PipelineRepository, *, max_repo_size_mb: int
    ) -> CloneTarget:
        return get_clone_target(
            repository.github_repo_id,
            repository.owner,
            repository.name,
            access_token,
            max_repo_size_mb=max_repo_size_mb,
        )

    def clone(
        target: CloneTarget,
        run_dir: Path,
        *,
        max_repo_size_mb: int,
        max_source_files: int,
        deadline: float,
        clock: Clock,
        is_excluded: Callable[[Path], bool],
    ) -> str:
        return clone_repository(
            target,
            run_dir,
            max_repo_size_mb=max_repo_size_mb,
            max_source_files=max_source_files,
            deadline=deadline,
            clock=clock,
            is_excluded=is_excluded,
        )

    return AnalysisDependencies(
        session_factory=selected_session_factory,
        options=pipeline_options_from_settings(selected_settings),
        precheck=precheck,
        clone=clone,
        workspace_create=create_run_dir,
        workspace_cleanup=cleanup_run_dir,
        read_source_file=read_source_file,
    )


def execute_analysis_run(
    run_id: int,
    slot: CapacitySlot | None,
    *,
    dependencies: AnalysisDependencies | None = None,
) -> None:
    """Execute one queued run as a synchronous background-task callable."""
    started_at: float | None = None
    repository_id: int | None = None
    outcome = "error"
    reason = "unexpected_exception"
    exception_type: str | None = None
    selected_dependencies: AnalysisDependencies | None = None

    try:
        started_at = time.monotonic()
        logger.info(
            "analysis_task_started",
            extra={
                "run_id": run_id,
                "repository_id": None,
                "duration_ms": 0,
                "reason": "started",
            },
        )
        selected_dependencies = (
            dependencies
            if dependencies is not None
            else build_production_dependencies()
        )
        repository_data = _load_run_repository(
            selected_dependencies.session_factory, run_id
        )
        if repository_data is None:
            _fail_active_best_effort(selected_dependencies.session_factory, run_id)
            outcome = "failed"
            reason = "run_or_repository_not_found"
            return

        repository_id, github_repo_id, owner, name = repository_data
        from app.database.run_lifecycle import (
            RunStateConflict,
            transition_run_status,
        )

        try:
            transition_run_status(
                run_id,
                RUN_STATUS_QUEUED,
                RUN_STATUS_RUNNING,
                session_factory=selected_dependencies.session_factory,
            )
        except RunStateConflict:
            outcome = "conflict"
            reason = "run_status_changed"
            return

        repository = PipelineRepository(
            repository_id=repository_id,
            github_repo_id=github_repo_id,
            owner=owner,
            name=name,
        )
        from app.database.run_lifecycle import DatabaseStageRecorder
        from app.database.run_persistence import DatabaseResultSink

        stage_recorder = DatabaseStageRecorder(
            run_id, session_factory=selected_dependencies.session_factory
        )
        result_sink = DatabaseResultSink(selected_dependencies.session_factory, run_id)
        result = run_pipeline(
            run_id,
            repository,
            selected_dependencies.options,
            workspace_create=selected_dependencies.workspace_create,
            workspace_cleanup=selected_dependencies.workspace_cleanup,
            precheck=selected_dependencies.precheck,
            clone=selected_dependencies.clone,
            read_source_file=selected_dependencies.read_source_file,
            stage_recorder=stage_recorder,
            result_sink=result_sink,
            clock=selected_dependencies.clock,
        )
        finalized = _finalize_run(
            selected_dependencies.session_factory,
            run_id,
            result,
            sleep=selected_dependencies.sleep,
        )
        if not finalized:
            outcome = "finalize_failed"
            reason = "finalization_not_confirmed"
            return

        _prune_runs(selected_dependencies.session_factory, repository_id)
        outcome = "completed" if result.success else "failed"
        reason = (
            "completed"
            if result.success
            else (result.error_code or _ANALYSIS_FAILED_CODE)
        )
    except Exception as error:
        exception_type = type(error).__name__
        reason = "unexpected_exception"
        if selected_dependencies is not None:
            _fail_active_best_effort(selected_dependencies.session_factory, run_id)
        else:
            _fail_with_production_session(run_id)
    finally:
        if slot is not None:
            try:
                slot.release()
            except Exception as error:
                if exception_type is None:
                    exception_type = type(error).__name__
                outcome = "error"
                reason = "capacity_release_failed"

        duration_ms = 0
        if started_at is not None:
            try:
                duration_ms = max(
                    int((time.monotonic() - started_at) * 1000),
                    0,
                )
            except Exception as error:
                if exception_type is None:
                    exception_type = type(error).__name__
                outcome = "error"
                reason = "duration_measurement_failed"
        extra: dict[str, object] = {
            "run_id": run_id,
            "repository_id": repository_id,
            "outcome": outcome,
            "duration_ms": duration_ms,
            "reason": reason,
        }
        if exception_type is not None:
            extra["exception_type"] = exception_type
        logger.info("analysis_task_finished", extra=extra)


def _load_run_repository(
    session_factory: sessionmaker[Session], run_id: int
) -> tuple[int, int, str, str] | None:
    with session_factory() as database_session:
        run = database_session.get(AnalysisRun, run_id)
        if run is None:
            return None
        repository = database_session.get(Repository, run.repository_id)
        if repository is None:
            return None
        values = (
            repository.id,
            repository.github_repo_id,
            repository.owner,
            repository.name,
        )

    repository_id, github_repo_id, owner, name = values
    for identifier in (repository_id, github_repo_id):
        if (
            isinstance(identifier, bool)
            or not isinstance(identifier, int)
            or identifier <= 0
        ):
            raise ValueError("Stored repository identifiers are invalid.")
    if (
        not isinstance(owner, str)
        or not GITHUB_USERNAME_PATTERN.fullmatch(owner)
        or not isinstance(name, str)
        or not REPOSITORY_NAME_PATTERN.fullmatch(name)
        or name in {".", ".."}
    ):
        raise ValueError("Stored repository identity is invalid.")
    return values


def _finalize_run(
    session_factory: sessionmaker[Session],
    run_id: int,
    result: PipelineResult,
    *,
    sleep: Sleep,
) -> bool:
    from app.database.run_lifecycle import finalize_run

    return finalize_run(session_factory, run_id, result, sleep=sleep)


def _prune_runs(session_factory: sessionmaker[Session], repository_id: int) -> None:
    from app.database.run_retention import prune_runs

    prune_runs(session_factory, repository_id)


def _fail_with_production_session(run_id: int) -> None:
    try:
        from app.database.session import SessionLocal

        _fail_active_best_effort(SessionLocal, run_id)
    except Exception as error:
        logger.error(
            "analysis_fail_transition_failed",
            extra={"run_id": run_id, "exception_type": type(error).__name__},
        )


def _fail_active_best_effort(
    session_factory: sessionmaker[Session], run_id: int
) -> None:
    try:
        fail_active_run(session_factory, run_id)
    except Exception as error:
        logger.error(
            "analysis_fail_transition_failed",
            extra={"run_id": run_id, "exception_type": type(error).__name__},
        )


def _is_active_run_violation(error: IntegrityError) -> bool:
    diagnostic = getattr(error.orig, "diag", None)
    return (
        getattr(diagnostic, "sqlstate", None) == "23505"
        and getattr(diagnostic, "constraint_name", None) == _ACTIVE_RUN_INDEX
    )
