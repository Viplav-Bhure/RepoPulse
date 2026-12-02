"""Pure orchestration for one bounded repository analysis."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from app.analyzer.discovery import (
    DiscoveredFile,
    DiscoveryWarning,
    SourceReader,
    discover_files,
    is_excluded,
)
from app.analyzer.metrics import MetricsResult, extract_metrics
from app.analyzer.static_rules import (
    DEFAULT_THRESHOLDS,
    DuplicateScanner,
    StaticFileInput,
    StaticFinding,
    StaticThresholds,
    check_thresholds,
)
from app.github.client import GitHubClientError
from app.github.clone import (
    CloneAnalysisError,
    CloneTarget,
    CloneTimedOutError,
    RepositoryTooLargeError,
    RepositoryUnavailableError,
)
from app.github.workspace import (
    CleanupWarning,
    SourceReadError,
    WorkspaceError,
)
from app.security.scanner import SecurityScanner
from app.security.types import SecurityFinding

logger = logging.getLogger(__name__)

PipelineStage = Literal[
    "cloning",
    "discovery",
    "metrics",
    "static_analysis",
    "security",
    "persisting",
    "cleanup",
]

_REPOSITORY_TOO_LARGE = "Repository too large for current analysis limits."
_REPOSITORY_UNAVAILABLE = ("repo_unavailable", "Unable to retrieve repository.")
_ANALYSIS_FAILED = ("analysis_failed", "Repository analysis failed.")
_NO_SUPPORTED_FILES = ("no_supported_files", "Repository analysis failed.")
_TIMED_OUT = ("timed_out", "Analysis timed out.")
_CLEANUP_FAILED = CleanupWarning(
    stage="cleanup",
    code="cleanup_failed",
    message="Temporary files could not be fully removed.",
)

_DUPLICATE_WARNING_MAP: dict[str, tuple[str, str]] = {
    "source_byte_cap": (
        "duplicate_source_byte_cap",
        "Duplicate-code analysis stopped scanning after reaching its source size "
        "limit.",
    ),
    "total_token_cap": (
        "duplicate_total_token_cap",
        "Duplicate-code analysis stopped scanning after reaching its token limit.",
    ),
    "file_token_cap": (
        "duplicate_file_token_cap",
        "Duplicate-code analysis skipped one or more very large files.",
    ),
    "finding_cap": (
        "duplicate_finding_cap",
        "Only the largest duplicate-code findings are shown.",
    ),
}
_SECURITY_WARNING_MAP: dict[str, tuple[str, str]] = {
    "file_finding_cap": (
        "security_file_finding_cap",
        "Some files have more security findings than are shown.",
    ),
    "finding_cap": (
        "security_finding_cap",
        "Only the first security findings are shown.",
    ),
}


@dataclass(frozen=True, slots=True)
class PipelineOptions:
    workspace_root: Path
    thresholds: StaticThresholds = DEFAULT_THRESHOLDS
    max_source_file_size_bytes: int = 1_048_576
    max_repo_size_mb: int = 50
    max_source_files: int = 1_000
    analysis_timeout_seconds: int = 300
    clone_timeout_seconds: int = 120

    def __post_init__(self) -> None:
        for name, value in (
            ("max_source_file_size_bytes", self.max_source_file_size_bytes),
            ("max_repo_size_mb", self.max_repo_size_mb),
            ("max_source_files", self.max_source_files),
            ("analysis_timeout_seconds", self.analysis_timeout_seconds),
            ("clone_timeout_seconds", self.clone_timeout_seconds),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer.")
        if not isinstance(self.thresholds, StaticThresholds):
            raise TypeError("thresholds must be StaticThresholds.")


@dataclass(frozen=True, slots=True)
class PipelineRepository:
    repository_id: int
    github_repo_id: int
    owner: str
    name: str


@dataclass(frozen=True, slots=True)
class PipelineWarning:
    stage: PipelineStage
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class PipelineFileResult:
    file: DiscoveredFile
    metrics: MetricsResult
    static_findings: tuple[StaticFinding, ...]
    security_findings: tuple[SecurityFinding, ...]


@dataclass(frozen=True, slots=True)
class PipelineResult:
    success: bool
    commit_sha: str | None
    files: tuple[PipelineFileResult, ...]
    warnings: tuple[DiscoveryWarning | PipelineWarning | CleanupWarning, ...]
    stage: PipelineStage
    error_code: str | None = None
    error_message: str | None = None


class StageRecorder(Protocol):
    def set_stage(self, stage: PipelineStage) -> None: ...


class ResultSink(Protocol):
    def persist(self, result: PipelineResult) -> None: ...


class Precheck(Protocol):
    def __call__(
        self, repository: PipelineRepository, *, max_repo_size_mb: int
    ) -> CloneTarget: ...


class Clone(Protocol):
    def __call__(
        self,
        target: CloneTarget,
        run_dir: Path,
        *,
        max_repo_size_mb: int,
        max_source_files: int,
        deadline: float,
        clock: Callable[[], float],
        is_excluded: Callable[[Path], bool],
    ) -> str: ...


class WorkspaceCreate(Protocol):
    def __call__(self, root: Path, run_id: int) -> Path: ...


class WorkspaceCleanup(Protocol):
    def __call__(self, root: Path, run_dir: Path) -> CleanupWarning | None: ...


class _DeadlineExceeded(Exception):
    pass


class _PipelineFailure(Exception):
    def __init__(self, error_code: str, message: str) -> None:
        super().__init__()
        self.error_code = error_code
        self.message = message


@dataclass(slots=True)
class _RunState:
    stage: PipelineStage = "cloning"
    stage_started_at: float | None = None
    stage_active: bool = False
    warnings: list[DiscoveryWarning | PipelineWarning | CleanupWarning] = field(
        default_factory=list
    )
    skip_counts: dict[str, int] | None = None
    files: tuple[PipelineFileResult, ...] = ()
    commit_sha: str | None = None


def run_pipeline(
    run_id: int,
    repository: PipelineRepository,
    options: PipelineOptions,
    *,
    workspace_create: WorkspaceCreate,
    workspace_cleanup: WorkspaceCleanup,
    precheck: Precheck,
    clone: Clone,
    read_source_file: SourceReader,
    stage_recorder: StageRecorder,
    result_sink: ResultSink,
    clock: Callable[[], float] = time.monotonic,
) -> PipelineResult:
    """Run the bounded analysis without database, settings, or request access."""
    state = _RunState()
    started_at = clock()
    deadline = started_at + options.analysis_timeout_seconds
    run_dir: Path | None = None
    failure: _PipelineFailure | None = None
    unexpected_type: str | None = None

    def check_deadline() -> None:
        if clock() >= deadline:
            raise _DeadlineExceeded()

    def start_stage(
        stage: PipelineStage, *, check_deadline_before: bool = True
    ) -> None:
        if check_deadline_before:
            check_deadline()
        state.stage = stage
        state.stage_started_at = clock()
        state.stage_active = True
        logger.info(
            "analysis_stage_started",
            extra={
                "run_id": run_id,
                "repository_id": repository.repository_id,
                "stage": stage,
                "duration_ms": 0,
                "reason": "started",
            },
        )
        stage_recorder.set_stage(stage)

    def finish_stage(reason: str = "completed") -> None:
        if not state.stage_active or state.stage_started_at is None:
            return
        extra: dict[str, object] = {
            "run_id": run_id,
            "repository_id": repository.repository_id,
            "stage": state.stage,
            "duration_ms": _duration_ms(clock, state.stage_started_at),
            "reason": reason,
        }
        if state.stage == "discovery" and state.skip_counts:
            extra["skip_counts"] = state.skip_counts
        logger.info(
            "analysis_stage_completed",
            extra=extra,
        )
        state.stage_active = False
        state.stage_started_at = None

    logger.info(
        "analysis_started",
        extra={
            "run_id": run_id,
            "repository_id": repository.repository_id,
            "stage": "cloning",
            "duration_ms": 0,
            "reason": "requested",
        },
    )

    try:
        start_stage("cloning")
        run_dir = workspace_create(options.workspace_root, run_id)
        check_deadline()
        target = precheck(repository, max_repo_size_mb=options.max_repo_size_mb)
        check_deadline()
        clone_started_at = clock()
        clone_deadline = min(deadline, clone_started_at + options.clone_timeout_seconds)
        state.commit_sha = clone(
            target,
            run_dir,
            max_repo_size_mb=options.max_repo_size_mb,
            max_source_files=options.max_source_files,
            deadline=clone_deadline,
            clock=clock,
            is_excluded=is_excluded,
        )
        check_deadline()
        finish_stage()

        repository_dir = run_dir / "repository"
        start_stage("discovery")
        discovery = discover_files(
            repository_dir,
            max_file_size_bytes=options.max_source_file_size_bytes,
            reader=read_source_file,
            deadline_check=check_deadline,
        )
        state.warnings.extend(discovery.warnings)
        if discovery.skip_counts:
            state.skip_counts = dict(discovery.skip_counts)
        check_deadline()
        finish_stage()
        files = discovery.files
        if not files:
            raise _PipelineFailure(*_NO_SUPPORTED_FILES)

        start_stage("metrics")
        metrics_by_path: dict[str, MetricsResult] = {}
        unusable_paths: list[str] = []
        for discovered_file in files:
            check_deadline()
            source_bytes = read_source_file(
                repository_dir,
                discovered_file.path,
                options.max_source_file_size_bytes,
            )
            metrics = extract_metrics(source_bytes, discovered_file.path)
            if not metrics.usable:
                unusable_paths.append(discovered_file.path)
            else:
                metrics_by_path[discovered_file.path] = metrics
            check_deadline()
        _append_unusable_warnings(state.warnings, unusable_paths)
        if not metrics_by_path:
            finish_stage()
            raise _PipelineFailure(*_NO_SUPPORTED_FILES)
        finish_stage()

        usable_file_list: list[DiscoveredFile] = []
        for item in files:
            check_deadline()
            if item.path in metrics_by_path:
                usable_file_list.append(item)
            check_deadline()
        usable_files = tuple(usable_file_list)
        start_stage("static_analysis")
        static_findings_by_path: dict[str, list[StaticFinding]] = {}
        for item in usable_files:
            check_deadline()
            static_findings_by_path[item.path] = list(
                check_thresholds(
                    StaticFileInput(
                        path=item.path,
                        kind=item.kind,
                        language=item.language,
                        metrics=metrics_by_path[item.path],
                    ),
                    options.thresholds,
                )
            )
            check_deadline()
        duplicate_scanner = DuplicateScanner()
        for discovered_file in usable_files:
            check_deadline()
            source_bytes = read_source_file(
                repository_dir,
                discovered_file.path,
                options.max_source_file_size_bytes,
            )
            duplicate_scanner.add_file(
                discovered_file.path,
                discovered_file.kind,
                discovered_file.language,
                source_bytes,
            )
            check_deadline()
        check_deadline()
        duplicate_result = duplicate_scanner.finish()
        check_deadline()
        for finding in duplicate_result.findings:
            static_findings_by_path[finding.path].append(finding)
        state.warnings.extend(
            _scanner_warnings(
                "static_analysis",
                duplicate_result.truncation_reasons,
                _DUPLICATE_WARNING_MAP,
            )
        )
        finish_stage()

        start_stage("security")
        security_scanner = SecurityScanner()
        for discovered_file in usable_files:
            check_deadline()
            source_bytes = read_source_file(
                repository_dir,
                discovered_file.path,
                options.max_source_file_size_bytes,
            )
            security_scanner.add_file(
                discovered_file.path,
                discovered_file.kind,
                discovered_file.language,
                source_bytes,
            )
            check_deadline()
        check_deadline()
        security_result = security_scanner.finish()
        check_deadline()
        security_by_path: dict[str, list[SecurityFinding]] = {
            item.path: [] for item in usable_files
        }
        for finding in security_result.findings:
            security_by_path[finding.path].append(finding)
        state.warnings.extend(
            _scanner_warnings(
                "security",
                security_result.truncation_reasons,
                _SECURITY_WARNING_MAP,
            )
        )
        file_results: list[PipelineFileResult] = []
        for item in usable_files:
            check_deadline()
            file_results.append(
                PipelineFileResult(
                    file=item,
                    metrics=metrics_by_path[item.path],
                    static_findings=tuple(static_findings_by_path[item.path]),
                    security_findings=tuple(security_by_path[item.path]),
                )
            )
            check_deadline()
        state.files = tuple(file_results)
        finish_stage()

        start_stage("persisting")
        check_deadline()
        result_sink.persist(
            PipelineResult(
                success=True,
                commit_sha=state.commit_sha,
                files=state.files,
                warnings=tuple(state.warnings),
                stage="persisting",
            )
        )
        finish_stage()
        start_stage("cleanup", check_deadline_before=False)
    except _PipelineFailure as error:
        failure = error
        finish_stage(error.error_code)
    except _DeadlineExceeded:
        failure = _PipelineFailure(*_TIMED_OUT)
        finish_stage(failure.error_code)
    except Exception as error:
        failure = _failure_for_exception(error)
        unexpected_type = (
            None
            if isinstance(
                error,
                (
                    RepositoryTooLargeError,
                    RepositoryUnavailableError,
                    CloneTimedOutError,
                    CloneAnalysisError,
                    GitHubClientError,
                    WorkspaceError,
                    SourceReadError,
                ),
            )
            else type(error).__name__
        )
        finish_stage(failure.error_code)
    finally:
        if run_dir is not None:
            cleanup_already_started = (
                state.stage == "cleanup"
                and state.stage_active
                and state.stage_started_at is not None
            )
            if cleanup_already_started:
                cleanup_started_at = state.stage_started_at
            else:
                cleanup_started_at = clock()
                logger.info(
                    "analysis_stage_started",
                    extra={
                        "run_id": run_id,
                        "repository_id": repository.repository_id,
                        "stage": "cleanup",
                        "duration_ms": 0,
                        "reason": "started",
                    },
                )
            cleanup_exception_type: str | None = None
            try:
                cleanup_warning = workspace_cleanup(options.workspace_root, run_dir)
            except Exception as error:
                cleanup_warning = _CLEANUP_FAILED
                cleanup_exception_type = type(error).__name__
            if cleanup_warning is not None:
                state.warnings.append(_CLEANUP_FAILED)
            cleanup_extra: dict[str, object] = {
                "run_id": run_id,
                "repository_id": repository.repository_id,
                "stage": "cleanup",
                "duration_ms": _duration_ms(clock, cleanup_started_at),
                "reason": (
                    "cleanup_failed" if cleanup_warning is not None else "completed"
                ),
            }
            if cleanup_exception_type is not None:
                cleanup_extra["exception_type"] = cleanup_exception_type
            logger.info(
                "analysis_stage_completed",
                extra=cleanup_extra,
            )

    elapsed_ms = _duration_ms(clock, started_at)
    if failure is not None:
        result = PipelineResult(
            success=False,
            commit_sha=state.commit_sha,
            files=state.files,
            warnings=tuple(state.warnings),
            stage=state.stage,
            error_code=failure.error_code,
            error_message=failure.message,
        )
        logger.error(
            "analysis_failed",
            extra={
                "run_id": run_id,
                "repository_id": repository.repository_id,
                "stage": state.stage,
                "duration_ms": elapsed_ms,
                "reason": failure.error_code,
                **(
                    {"exception_type": unexpected_type}
                    if unexpected_type is not None
                    else {}
                ),
            },
        )
        return result

    result = PipelineResult(
        success=True,
        commit_sha=state.commit_sha,
        files=state.files,
        warnings=tuple(state.warnings),
        stage="cleanup",
    )
    logger.info(
        "analysis_completed",
        extra={
            "run_id": run_id,
            "repository_id": repository.repository_id,
            "stage": "cleanup",
            "duration_ms": elapsed_ms,
            "reason": "completed",
        },
    )
    return result


def _append_unusable_warnings(
    warnings: list[DiscoveryWarning | PipelineWarning | CleanupWarning],
    paths: list[str],
) -> None:
    for path in paths[:50]:
        warnings.append(
            PipelineWarning(
                stage="metrics",
                code="file_unusable",
                message=f"Skipped {path}: syntax errors prevented analysis.",
            )
        )
    remaining = len(paths) - 50
    if remaining > 0:
        warnings.append(
            PipelineWarning(
                stage="metrics",
                code="file_unusable_more",
                message=f"{remaining} more file(s) could not be parsed.",
            )
        )


def _scanner_warnings(
    stage: Literal["static_analysis", "security"],
    reasons: tuple[str, ...],
    mapping: dict[str, tuple[str, str]],
) -> tuple[PipelineWarning, ...]:
    warnings: list[PipelineWarning] = []
    seen_codes: set[str] = set()
    for reason in reasons:
        mapped = mapping.get(reason)
        if mapped is None:
            continue
        code, message = mapped
        if code not in seen_codes:
            warnings.append(PipelineWarning(stage=stage, code=code, message=message))
            seen_codes.add(code)
    return tuple(warnings)


def _failure_for_exception(error: Exception) -> _PipelineFailure:
    if isinstance(error, RepositoryTooLargeError):
        return _PipelineFailure("repo_too_large", _REPOSITORY_TOO_LARGE)
    if isinstance(error, (RepositoryUnavailableError, GitHubClientError)):
        return _PipelineFailure(*_REPOSITORY_UNAVAILABLE)
    if isinstance(error, CloneTimedOutError):
        return _PipelineFailure(*_TIMED_OUT)
    if isinstance(error, (CloneAnalysisError, WorkspaceError)):
        return _PipelineFailure(*_ANALYSIS_FAILED)
    if isinstance(error, SourceReadError):
        return _PipelineFailure(*_ANALYSIS_FAILED)
    return _PipelineFailure(*_ANALYSIS_FAILED)


def _duration_ms(clock: Callable[[], float], started_at: float) -> int:
    return max(0, round((clock() - started_at) * 1_000))
