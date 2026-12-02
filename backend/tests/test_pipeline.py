from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from app.analyzer import pipeline
from app.analyzer.metrics import MetricsResult
from app.analyzer.static_rules import (
    DEFAULT_THRESHOLDS,
    DuplicateScanner,
)
from app.database.run_persistence import StaleAnalysisRunError
from app.github.client import GitHubClientError
from app.github.clone import (
    CloneAnalysisError,
    CloneTarget,
    CloneTimedOutError,
    RepositoryTooLargeError,
    RepositoryUnavailableError,
    clone_repository,
)
from app.github.workspace import (
    CleanupWarning,
    SourceReadError,
    WorkspaceError,
    cleanup_run_dir,
    create_run_dir,
    read_source_file,
)
from app.security.scanner import SecurityScanner

_COMMIT_SHA = "a" * 40
_TARGET = CloneTarget(123, "alice", "fixture", 0)
_REPOSITORY = pipeline.PipelineRepository(9, 123, "alice", "fixture")


class _Recorder:
    def __init__(self) -> None:
        self.stages: list[str] = []

    def set_stage(self, stage: pipeline.PipelineStage) -> None:
        self.stages.append(stage)


class _Sink:
    def __init__(self) -> None:
        self.results: list[pipeline.PipelineResult] = []

    def persist(self, result: pipeline.PipelineResult) -> None:
        self.results.append(result)


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def _options(root: Path, **overrides: object) -> pipeline.PipelineOptions:
    values: dict[str, object] = {"workspace_root": root / "work"}
    values.update(overrides)
    return pipeline.PipelineOptions(**values)  # type: ignore[arg-type]


def test_pipeline_options_use_phase_defaults_and_validate_positive_limits(
    tmp_path: Path,
) -> None:
    options = pipeline.PipelineOptions(tmp_path)
    assert options.thresholds is DEFAULT_THRESHOLDS
    assert options.max_source_file_size_bytes == 1_048_576
    assert options.max_repo_size_mb == 50
    assert options.max_source_files == 1_000
    assert options.analysis_timeout_seconds == 300
    assert options.clone_timeout_seconds == 120
    with pytest.raises(ValueError):
        pipeline.PipelineOptions(tmp_path, clone_timeout_seconds=0)


def _precheck(
    repository: pipeline.PipelineRepository, *, max_repo_size_mb: int
) -> CloneTarget:
    del repository, max_repo_size_mb
    return _TARGET


def _fake_clone(
    target: CloneTarget,
    run_dir: Path,
    *,
    max_repo_size_mb: int,
    max_source_files: int,
    deadline: float,
    clock: Callable[[], float],
    is_excluded: Callable[[Path], bool],
) -> str:
    del target, max_repo_size_mb, max_source_files, deadline, clock, is_excluded
    repository_dir = run_dir / "repository"
    repository_dir.mkdir()
    (repository_dir / "main.py").write_bytes(b"def value():\n    return 1\n")
    return _COMMIT_SHA


def _run(
    root: Path,
    *,
    clone: pipeline.Clone = _fake_clone,
    precheck: pipeline.Precheck = _precheck,
    workspace_create: pipeline.WorkspaceCreate = create_run_dir,
    workspace_cleanup: pipeline.WorkspaceCleanup = cleanup_run_dir,
    reader=read_source_file,
    stage_recorder: _Recorder | None = None,
    result_sink: _Sink | None = None,
    clock: Callable[[], float] = lambda: 0.0,
    options: pipeline.PipelineOptions | None = None,
) -> tuple[pipeline.PipelineResult, _Recorder, _Sink]:
    recorder = stage_recorder or _Recorder()
    sink = result_sink or _Sink()
    result = pipeline.run_pipeline(
        41,
        _REPOSITORY,
        options or _options(root),
        workspace_create=workspace_create,
        workspace_cleanup=workspace_cleanup,
        precheck=precheck,
        clone=clone,
        read_source_file=reader,
        stage_recorder=recorder,
        result_sink=sink,
        clock=clock,
    )
    return result, recorder, sink


def _write_repository(run_dir: Path, files: dict[str, bytes]) -> None:
    repository_dir = run_dir / "repository"
    repository_dir.mkdir()
    for relative_path, content in files.items():
        file_path = repository_dir / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content)


def test_pipeline_stage_order_single_read_per_consumer_and_production_clone_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = ("z.py", "a.py", "m.py")
    files = {path: b"def value():\n    return 1\n" for path in paths}
    duplicate_order: list[str] = []
    security_order: list[str] = []
    read_counts: Counter[str] = Counter()
    clone_kwargs: dict[str, object] = {}
    created: list[Path] = []
    cleaned: list[Path] = []

    class RecordingDuplicateScanner(DuplicateScanner):
        def add_file(self, path, kind, language, source_bytes):
            duplicate_order.append(path)
            super().add_file(path, kind, language, source_bytes)

    class RecordingSecurityScanner(SecurityScanner):
        def add_file(self, path, kind, language, source_bytes):
            security_order.append(path)
            super().add_file(path, kind, language, source_bytes)

    monkeypatch.setattr(pipeline, "DuplicateScanner", RecordingDuplicateScanner)
    monkeypatch.setattr(pipeline, "SecurityScanner", RecordingSecurityScanner)

    def create(root: Path, run_id: int) -> Path:
        run_dir = create_run_dir(root, run_id)
        created.append(run_dir)
        return run_dir

    def cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        cleaned.append(run_dir)
        return cleanup_run_dir(root, run_dir)

    def clone(target, run_dir, **kwargs):
        clone_kwargs.update(kwargs)
        _write_repository(run_dir, files)
        return _COMMIT_SHA

    def reader(root: Path, relative_path: str, max_bytes: int) -> bytes:
        read_counts[relative_path] += 1
        return read_source_file(root, relative_path, max_bytes)

    result, recorder, sink = _run(
        tmp_path,
        clone=clone,
        workspace_create=create,
        workspace_cleanup=cleanup,
        reader=reader,
    )

    assert result.success
    assert result.commit_sha == _COMMIT_SHA
    assert result.stage == "cleanup"
    assert recorder.stages == [
        "cloning",
        "discovery",
        "metrics",
        "static_analysis",
        "security",
        "persisting",
        "cleanup",
    ]
    assert sink.results[0].stage == "persisting"
    assert duplicate_order == ["a.py", "m.py", "z.py"]
    assert security_order == duplicate_order
    assert read_counts == Counter({path: 4 for path in paths})
    assert "test_source_override" not in clone_kwargs
    assert clone_kwargs["is_excluded"] is pipeline.is_excluded
    assert cleaned[0] is created[0]


def _git(source: Path, *arguments: str, env: dict[str, str] | None = None) -> str:
    completed = subprocess.run(
        ["git", "-C", str(source), *arguments],
        check=True,
        capture_output=True,
        text=True,
        env=env,
        shell=False,
    )
    return completed.stdout.strip()


def _local_git_repository(root: Path, files: dict[str, bytes]) -> tuple[Path, str]:
    source = root / "source-repository"
    source.mkdir()
    subprocess.run(
        ["git", "-C", str(source), "init", "--quiet"],
        check=True,
        capture_output=True,
        shell=False,
    )
    for relative_path, content in files.items():
        file_path = source / relative_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(content)
    _git(source, "add", "--all")
    environment = os.environ.copy()
    environment.update(
        {
            "GIT_AUTHOR_NAME": "RepoPulse Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "RepoPulse Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "GIT_AUTHOR_DATE": "2020-01-02T03:04:05+00:00",
            "GIT_COMMITTER_DATE": "2020-01-02T03:04:05+00:00",
        }
    )
    _git(source, "commit", "--quiet", "-m", "fixture", env=environment)
    return source, _git(source, "rev-parse", "HEAD")


def test_real_clone_pipeline_covers_languages_unsupported_unusable_and_masking(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    secret_value = "fixture-secret-value-9283"
    source, expected_sha = _local_git_repository(
        tmp_path,
        {
            "src/main.py": (
                f'API_KEY = "{secret_value}"\n'
                "def compute(value):\n    return value + 1\n"
            ).encode(),
            "src/app.js": b"export function app() { return 1; }\n",
            "src/types.ts": b"export const count: number = 1;\n",
            "src/view.tsx": b"export const View = () => <div>OK</div>;\n",
            "src/broken.py": b"def broken(:\n    return (\n",
            "docs/example.go": b"package example\n",
        },
    )
    read_counts: Counter[str] = Counter()

    def local_clone(target, run_dir, **kwargs):
        return clone_repository(
            target,
            run_dir,
            max_repo_size_mb=kwargs["max_repo_size_mb"],
            max_source_files=kwargs["max_source_files"],
            deadline=kwargs["deadline"],
            clock=kwargs["clock"],
            is_excluded=kwargs["is_excluded"],
            test_source_override=source.as_uri(),
        )

    def reader(root: Path, relative_path: str, max_bytes: int) -> bytes:
        read_counts[relative_path] += 1
        return read_source_file(root, relative_path, max_bytes)

    caplog.set_level(logging.INFO, logger="app.analyzer.pipeline")
    result, _, _ = _run(tmp_path, clone=local_clone, reader=reader)

    assert result.success
    assert result.commit_sha == expected_sha
    assert [item.file.path for item in result.files] == [
        "src/app.js",
        "src/main.py",
        "src/types.ts",
        "src/view.tsx",
    ]
    assert read_counts["src/main.py"] == 4
    assert read_counts["src/broken.py"] == 2
    warnings = {
        (warning.stage, warning.code): warning.message for warning in result.warnings
    }
    assert warnings[("discovery", "unsupported_files")] == (
        "This repository contains unsupported files. Supported files were analyzed."
    )
    assert warnings[("metrics", "file_unusable")] == (
        "Skipped src/broken.py: syntax errors prevented analysis."
    )
    findings = [
        finding
        for item in result.files
        for finding in item.security_findings
        if finding.type == "hardcoded_secret"
    ]
    assert len(findings) == 1
    assert findings[0].masked_excerpt == 'API_KEY = "[REDACTED]"'
    assert secret_value not in caplog.text


def test_unusable_warning_cap_and_no_usable_file_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {f"file-{index:02}.py": b"pass\n" for index in range(52)}

    def clone(target, run_dir, **kwargs):
        del target, kwargs
        _write_repository(run_dir, files)
        return _COMMIT_SHA

    monkeypatch.setattr(
        pipeline,
        "extract_metrics",
        lambda source, path: MetricsResult(2, False, None, (), ()),
    )
    result, recorder, sink = _run(tmp_path, clone=clone)

    file_warnings = [item for item in result.warnings if item.code == "file_unusable"]
    more_warnings = [
        item for item in result.warnings if item.code == "file_unusable_more"
    ]
    assert not result.success
    assert result.error_code == "no_supported_files"
    assert result.error_message == "Repository analysis failed."
    assert result.stage == "metrics"
    assert len(file_warnings) == 50
    assert file_warnings[0].message == (
        "Skipped file-00.py: syntax errors prevented analysis."
    )
    assert len(more_warnings) == 1
    assert more_warnings[0].message == "2 more file(s) could not be parsed."
    assert not sink.results
    assert recorder.stages == ["cloning", "discovery", "metrics"]


@pytest.mark.parametrize(
    ("source", "expected_code", "expected_message"),
    [
        (
            RepositoryTooLargeError(),
            "repo_too_large",
            "Repository too large for current analysis limits.",
        ),
        (
            RepositoryUnavailableError(),
            "repo_unavailable",
            "Unable to retrieve repository.",
        ),
        (
            GitHubClientError("do not expose"),
            "repo_unavailable",
            "Unable to retrieve repository.",
        ),
        (CloneTimedOutError(), "timed_out", "Analysis timed out."),
        (CloneAnalysisError(), "analysis_failed", "Repository analysis failed."),
        (
            RuntimeError("do not expose"),
            "analysis_failed",
            "Repository analysis failed.",
        ),
    ],
)
@pytest.mark.parametrize("failure_stage", ["precheck", "clone"])
def test_pipeline_maps_clone_and_precheck_failures(
    tmp_path: Path,
    source: Exception,
    expected_code: str,
    expected_message: str,
    failure_stage: str,
) -> None:
    def fail(*args, **kwargs):
        del args, kwargs
        raise source

    result, _, _ = _run(
        tmp_path,
        precheck=fail if failure_stage == "precheck" else _precheck,
        clone=fail if failure_stage == "clone" else _fake_clone,
    )

    assert not result.success
    assert result.error_code == expected_code
    assert result.error_message == expected_message
    assert result.stage == "cloning"


def test_workspace_and_discovery_failures_map_to_fixed_results(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def fail_workspace(root: Path, run_id: int) -> Path:
        del root, run_id
        raise WorkspaceError("unsafe workspace details")

    result, _, _ = _run(tmp_path, workspace_create=fail_workspace)
    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        "cloning",
    )

    def no_supported_clone(target, run_dir, **kwargs):
        del target, kwargs
        _write_repository(run_dir, {"README.go": b"package readme\n"})
        return _COMMIT_SHA

    caplog.set_level(logging.INFO, logger="app.analyzer.pipeline")
    result, _, _ = _run(
        tmp_path,
        clone=no_supported_clone,
        options=_options(tmp_path, workspace_root=tmp_path / "work-discovery"),
    )
    assert (result.error_code, result.error_message, result.stage) == (
        "no_supported_files",
        "Repository analysis failed.",
        "discovery",
    )
    assert result.warnings[0].code == "unsupported_files"
    discovery_complete = next(
        record
        for record in caplog.records
        if record.getMessage() == "analysis_stage_completed"
        and getattr(record, "stage", None) == "discovery"
    )
    assert discovery_complete.skip_counts == {"unsupported_files": 1}


def test_discovery_read_failure_is_a_p34_skip_warning(tmp_path: Path) -> None:
    def clone(target, run_dir, **kwargs):
        del target, kwargs
        _write_repository(run_dir, {"source.py": b"pass\n"})
        return _COMMIT_SHA

    def unreadable(root: Path, relative_path: str, max_bytes: int) -> bytes:
        del root, relative_path, max_bytes
        raise SourceReadError("unreadable")

    result, _, _ = _run(tmp_path, clone=clone, reader=unreadable)
    assert (result.error_code, result.stage) == ("no_supported_files", "discovery")
    assert result.warnings[0].code == "unreadable_file"
    assert result.warnings[0].message == "Skipped 1 unreadable file(s)."


def test_later_pass_read_failure_is_analysis_failed_and_cleans_exact_path(
    tmp_path: Path,
) -> None:
    created: list[Path] = []
    cleaned: list[Path] = []

    def create(root: Path, run_id: int) -> Path:
        run_dir = create_run_dir(root, run_id)
        created.append(run_dir)
        return run_dir

    def cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        cleaned.append(run_dir)
        return cleanup_run_dir(root, run_dir)

    calls = 0

    def reader(root: Path, relative_path: str, max_bytes: int) -> bytes:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise SourceReadError("unreadable")
        return read_source_file(root, relative_path, max_bytes)

    result, _, _ = _run(
        tmp_path,
        workspace_create=create,
        workspace_cleanup=cleanup,
        reader=reader,
    )

    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        "metrics",
    )
    assert cleaned[0] is created[0]


@pytest.mark.parametrize(
    ("patch_name", "stage"),
    [
        ("extract_metrics", "metrics"),
        ("check_thresholds", "static_analysis"),
    ],
)
def test_analysis_exceptions_from_metrics_and_thresholds_are_classified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    patch_name: str,
    stage: str,
) -> None:
    def fail(*args, **kwargs):
        del args, kwargs
        raise ArithmeticError("private diagnostic")

    monkeypatch.setattr(pipeline, patch_name, fail)
    result, _, _ = _run(tmp_path)
    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        stage,
    )


@pytest.mark.parametrize(
    ("scanner_name", "stage"),
    [("DuplicateScanner", "static_analysis"), ("SecurityScanner", "security")],
)
def test_scanner_failures_return_analysis_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scanner_name: str,
    stage: str,
) -> None:
    class FailingScanner:
        def add_file(self, *args, **kwargs):
            del args, kwargs
            raise ArithmeticError("private diagnostic")

        def finish(self):
            raise AssertionError("finish must not run")

    monkeypatch.setattr(pipeline, scanner_name, FailingScanner)
    result, _, _ = _run(tmp_path)
    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        stage,
    )


def test_persistence_failure_returns_analysis_failed(tmp_path: Path) -> None:
    class FailingSink:
        def persist(self, result: pipeline.PipelineResult) -> None:
            del result
            raise RuntimeError("private diagnostic")

    result, recorder, _ = _run(tmp_path, result_sink=FailingSink())  # type: ignore[arg-type]
    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        "persisting",
    )
    assert "private diagnostic" not in repr(result)
    assert recorder.stages[-1] == "persisting"


def test_stale_database_sink_returns_analysis_failed(tmp_path: Path) -> None:
    class StaleSink:
        def persist(self, result: pipeline.PipelineResult) -> None:
            del result
            raise StaleAnalysisRunError()

    result, recorder, _ = _run(tmp_path, result_sink=StaleSink())  # type: ignore[arg-type]
    assert (result.error_code, result.error_message, result.stage) == (
        "analysis_failed",
        "Repository analysis failed.",
        "persisting",
    )
    assert recorder.stages[-1] == "persisting"


def test_deadline_reached_when_persist_returns_still_completes_and_cleans(
    tmp_path: Path,
) -> None:
    clock = _Clock()
    created: list[Path] = []
    cleaned: list[Path] = []

    def create(root: Path, run_id: int) -> Path:
        run_dir = create_run_dir(root, run_id)
        created.append(run_dir)
        return run_dir

    def cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        cleaned.append(run_dir)
        return cleanup_run_dir(root, run_dir)

    class DeadlineSink(_Sink):
        def persist(self, result: pipeline.PipelineResult) -> None:
            super().persist(result)
            clock.advance(5)

    result, recorder, sink = _run(
        tmp_path,
        workspace_create=create,
        workspace_cleanup=cleanup,
        result_sink=DeadlineSink(),  # type: ignore[arg-type]
        clock=clock,
        options=_options(tmp_path, analysis_timeout_seconds=5),
    )

    assert clock() == 5
    assert result.success
    assert result.stage == "cleanup"
    assert result.error_code is None
    assert recorder.stages[-1] == "cleanup"
    assert sink.results[0].stage == "persisting"
    assert cleaned[0] is created[0]


def test_deadline_between_stages_and_after_clone_still_cleans(tmp_path: Path) -> None:
    clock = _Clock()
    order: list[str] = []

    def clone(target, run_dir, **kwargs):
        del target, run_dir, kwargs
        clock.advance(5)
        return _COMMIT_SHA

    def cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        order.append("cleanup")
        return cleanup_run_dir(root, run_dir)

    result, recorder, _ = _run(
        tmp_path,
        clone=clone,
        workspace_cleanup=cleanup,
        clock=clock,
        options=_options(tmp_path, analysis_timeout_seconds=5),
    )
    order.insert(0, "clone-returned")

    assert (result.error_code, result.stage) == ("timed_out", "cloning")
    assert result.error_message == "Analysis timed out."
    assert recorder.stages == ["cloning"]
    assert order == ["clone-returned", "cleanup"]


def test_clone_timeout_cleans_exact_path_after_clone_helper_kills_process_tree(
    tmp_path: Path,
) -> None:
    events: list[str] = []
    created: list[Path] = []
    cleaned: list[Path] = []

    def create(root: Path, run_id: int) -> Path:
        run_dir = create_run_dir(root, run_id)
        created.append(run_dir)
        return run_dir

    def clone(target, run_dir, **kwargs):
        del target, run_dir, kwargs
        events.append("process-tree-killed-and-reaped")
        raise CloneTimedOutError()

    def cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        assert events == ["process-tree-killed-and-reaped"]
        cleaned.append(run_dir)
        return cleanup_run_dir(root, run_dir)

    result, _, _ = _run(
        tmp_path,
        clone=clone,
        workspace_create=create,
        workspace_cleanup=cleanup,
    )
    assert (result.error_code, result.error_message, result.stage) == (
        "timed_out",
        "Analysis timed out.",
        "cloning",
    )
    assert cleaned[0] is created[0]


def test_deadline_between_files_stops_metrics_pass(tmp_path: Path) -> None:
    clock = _Clock()
    files = {"a.py": b"def a():\n    return 1\n", "b.py": b"def b():\n    return 2\n"}

    def clone(target, run_dir, **kwargs):
        del target, kwargs
        _write_repository(run_dir, files)
        return _COMMIT_SHA

    calls: Counter[str] = Counter()

    def reader(root: Path, relative_path: str, max_bytes: int) -> bytes:
        calls[relative_path] += 1
        content = read_source_file(root, relative_path, max_bytes)
        if relative_path == "a.py" and calls[relative_path] == 2:
            clock.advance(5)
        return content

    result, _, _ = _run(
        tmp_path,
        clone=clone,
        reader=reader,
        clock=clock,
        options=_options(tmp_path, analysis_timeout_seconds=5),
    )
    assert (result.error_code, result.stage) == ("timed_out", "metrics")
    assert calls == Counter({"a.py": 2, "b.py": 1})


@pytest.mark.parametrize(
    ("analysis_timeout", "clone_timeout", "expected_deadline"),
    [(80, 30, 40.0), (20, 30, 30.0)],
)
def test_clone_deadline_is_minimum_of_clone_and_analysis_limits(
    tmp_path: Path,
    analysis_timeout: int,
    clone_timeout: int,
    expected_deadline: float,
) -> None:
    received: list[float] = []

    def clone_with_file(target, run_dir, **kwargs):
        del target
        received.append(kwargs["deadline"])
        _write_repository(run_dir, {"main.py": b"pass\n"})
        return _COMMIT_SHA

    _run(
        tmp_path,
        clone=clone_with_file,
        clock=lambda: 10.0,
        options=_options(
            tmp_path,
            analysis_timeout_seconds=analysis_timeout,
            clone_timeout_seconds=clone_timeout,
        ),
    )
    assert received == [expected_deadline]


@pytest.mark.parametrize(
    ("analysis_timeout", "clone_timeout", "precheck_elapsed", "expected_deadline"),
    [(80, 30, 10, 40.0), (20, 30, 10, 20.0)],
)
def test_clone_timeout_starts_after_precheck_but_is_capped_by_analysis_deadline(
    tmp_path: Path,
    analysis_timeout: int,
    clone_timeout: int,
    precheck_elapsed: int,
    expected_deadline: float,
) -> None:
    clock = _Clock()
    received: list[float] = []

    def precheck(repository, *, max_repo_size_mb):
        del repository, max_repo_size_mb
        clock.advance(precheck_elapsed)
        return _TARGET

    def clone(target, run_dir, **kwargs):
        del target
        received.append(kwargs["deadline"])
        _write_repository(run_dir, {"main.py": b"pass\n"})
        return _COMMIT_SHA

    _run(
        tmp_path,
        precheck=precheck,
        clone=clone,
        clock=clock,
        options=_options(
            tmp_path,
            analysis_timeout_seconds=analysis_timeout,
            clone_timeout_seconds=clone_timeout,
        ),
    )
    assert received == [expected_deadline]


def test_cleanup_failure_warns_without_changing_success(tmp_path: Path) -> None:
    def failed_cleanup(root: Path, run_dir: Path) -> CleanupWarning:
        del root, run_dir
        return CleanupWarning(
            "cleanup", "cleanup_failed", "Temporary files could not be fully removed."
        )

    result, recorder, _ = _run(tmp_path, workspace_cleanup=failed_cleanup)
    assert result.success
    assert result.stage == "cleanup"
    assert recorder.stages[-1] == "cleanup"
    assert [(item.code, item.message) for item in result.warnings] == [
        ("cleanup_failed", "Temporary files could not be fully removed.")
    ]


def test_cleanup_exception_warns_without_changing_success(tmp_path: Path) -> None:
    def failed_cleanup(root: Path, run_dir: Path) -> CleanupWarning | None:
        del root, run_dir
        raise OSError("private path")

    result, _, _ = _run(tmp_path, workspace_cleanup=failed_cleanup)
    assert result.success
    assert result.error_code is None
    assert [(item.code, item.message) for item in result.warnings] == [
        ("cleanup_failed", "Temporary files could not be fully removed.")
    ]


def test_scanner_warning_codes_are_disambiguated_and_unusable_ignored() -> None:
    duplicate = pipeline._scanner_warnings(
        "static_analysis",
        (
            "source_byte_cap",
            "total_token_cap",
            "file_token_cap",
            "finding_cap",
            "finding_cap",
            "unusable_file",
        ),
        pipeline._DUPLICATE_WARNING_MAP,
    )
    security = pipeline._scanner_warnings(
        "security",
        ("file_finding_cap", "finding_cap", "unusable_file"),
        pipeline._SECURITY_WARNING_MAP,
    )
    assert [(item.code, item.message) for item in duplicate] == [
        (
            "duplicate_source_byte_cap",
            "Duplicate-code analysis stopped scanning after reaching its source "
            "size limit.",
        ),
        (
            "duplicate_total_token_cap",
            "Duplicate-code analysis stopped scanning after reaching its token limit.",
        ),
        (
            "duplicate_file_token_cap",
            "Duplicate-code analysis skipped one or more very large files.",
        ),
        (
            "duplicate_finding_cap",
            "Only the largest duplicate-code findings are shown.",
        ),
    ]
    assert [(item.code, item.message) for item in security] == [
        (
            "security_file_finding_cap",
            "Some files have more security findings than are shown.",
        ),
        ("security_finding_cap", "Only the first security findings are shown."),
    ]


def test_unexpected_error_logs_class_only_and_safe_fields(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    sensitive_path = str(tmp_path / "private-source.py")
    sensitive_source = "PRIVATE_SOURCE_CONTENT"
    caplog.set_level(logging.INFO, logger="app.analyzer.pipeline")

    def fail_precheck(repository, *, max_repo_size_mb):
        del repository, max_repo_size_mb
        raise RuntimeError(f"{sensitive_path} {sensitive_source} token=hidden")

    result, _, _ = _run(tmp_path, precheck=fail_precheck)

    assert result.error_code == "analysis_failed"
    assert any(
        getattr(record, "exception_type", None) == "RuntimeError"
        for record in caplog.records
    )
    assert sensitive_path not in caplog.text
    assert sensitive_source not in caplog.text
    assert "hidden" not in caplog.text
    forbidden_suffixes = (
        "code",
        "state",
        "token",
        "cookie",
        "secret",
        "key",
        "verifier",
    )
    for record in caplog.records:
        for field in record.__dict__:
            assert not field.lower().endswith(forbidden_suffixes)


def test_pipeline_import_does_not_load_app_config() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    code = (
        "import sys; import app.analyzer.pipeline; "
        "assert 'app.config' not in sys.modules"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=backend_root,
        check=False,
        capture_output=True,
        text=True,
        shell=False,
    )
    assert completed.returncode == 0, completed.stderr
