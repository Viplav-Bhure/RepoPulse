"""Background analysis service tests against local Git fixtures and PostgreSQL."""

from __future__ import annotations

import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer import pipeline
from app.analyzer.pipeline import PipelineOptions
from app.database.models import AnalysisRun, File, Finding, Repository, User
from app.database.run_lifecycle import transition_run_status
from app.database.run_states import (
    RUN_STATUS_COMPLETED,
    RUN_STATUS_FAILED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
)
from app.github.client import GitHubTransportError
from app.github.clone import (
    CloneTarget,
    clone_repository,
)
from app.github.workspace import cleanup_run_dir, create_run_dir, read_source_file
from app.services import analysis
from app.services.analysis import (
    AnalysisCapacity,
    AnalysisDependencies,
    build_production_dependencies,
    create_queued_run,
    execute_analysis_run,
)

_COMMIT_ENV = {
    "GIT_AUTHOR_NAME": "RepoPulse Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "RepoPulse Fixture",
    "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    "GIT_AUTHOR_DATE": "2020-01-02T03:04:05+00:00",
    "GIT_COMMITTER_DATE": "2020-01-02T03:04:05+00:00",
}
_FAKE_SECRET = "not-a-real-secret-value-9283"
_FAKE_TOKEN = "sentinel-production-token-not-real-9283"
# Log formatters may add these fields after LogRecord construction.
_FORMATTER_ADDED_FIELDS = {"message", "asctime"}


def _session_factory(connection: Connection) -> sessionmaker[Session]:
    return sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
    )


def _create_repository(connection: Connection, identity: int) -> int:
    with _session_factory(connection)() as database_session:
        user = User(github_user_id=identity, username=f"user-{identity}")
        database_session.add(user)
        database_session.flush()
        repository = Repository(
            user_id=user.id,
            github_repo_id=identity + 10_000,
            name=f"repo-{identity}",
            owner=f"user-{identity}",
        )
        database_session.add(repository)
        database_session.flush()
        repository_id = repository.id
        database_session.commit()
    return repository_id


def _create_terminal_run(
    connection: Connection,
    repository_id: int,
    status: str,
    created_at: datetime,
) -> int:
    with _session_factory(connection)() as database_session:
        run = AnalysisRun(
            repository_id=repository_id,
            status=status,
            created_at=created_at,
            completed_at=created_at,
        )
        database_session.add(run)
        database_session.flush()
        run_id = run.id
        database_session.commit()
    return run_id


def _read_run(connection: Connection, run_id: int) -> AnalysisRun:
    with _session_factory(connection)() as database_session:
        return database_session.execute(
            select(AnalysisRun).where(AnalysisRun.id == run_id)
        ).scalar_one()


def _read_runs(
    connection: Connection, repository_id: int
) -> list[tuple[int, str, datetime]]:
    with _session_factory(connection)() as database_session:
        rows = database_session.execute(
            select(AnalysisRun.id, AnalysisRun.status, AnalysisRun.created_at).where(
                AnalysisRun.repository_id == repository_id
            )
        ).all()
    return [(row.id, row.status, row.created_at) for row in rows]


def _newest_ids(runs: list[tuple[int, str, datetime]], status: str) -> list[int]:
    ordered = sorted(
        (run for run in runs if run[1] == status),
        key=lambda run: (run[2], run[0]),
        reverse=True,
    )
    return [run[0] for run in ordered]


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
    environment.update(_COMMIT_ENV)
    _git(source, "commit", "--quiet", "-m", "fixture", env=environment)
    return source, _git(source, "rev-parse", "HEAD")


def _complex_source() -> bytes:
    lines = [
        "API_TOKEN = " + repr(_FAKE_SECRET),
        "",
        "def choose(value):",
        "    result = 0",
    ]
    lines.extend(
        f"    if value == {index}: result += {index + 1}" for index in range(21)
    )
    lines.append("    return result")
    return ("\n".join(lines) + "\n").encode()


def _test_clone(source: Path):
    def clone(target, run_dir, **kwargs):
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

    return clone


def _dependencies(
    connection: Connection,
    root: Path,
    *,
    precheck=None,
    clone=None,
) -> AnalysisDependencies:
    def successful_precheck(
        repository: pipeline.PipelineRepository, *, max_repo_size_mb: int
    ) -> CloneTarget:
        del max_repo_size_mb
        return CloneTarget(
            repository.github_repo_id,
            repository.owner,
            repository.name,
            1,
        )

    def unused_clone(*args, **kwargs) -> str:
        raise AssertionError("clone should not be called in this case")

    return AnalysisDependencies(
        session_factory=_session_factory(connection),
        options=PipelineOptions(root / "temporary-workspaces"),
        precheck=precheck or successful_precheck,
        clone=clone or unused_clone,
        workspace_create=create_run_dir,
        workspace_cleanup=cleanup_run_dir,
        read_source_file=read_source_file,
    )


def _seed_retention_history(
    connection: Connection, repository_id: int
) -> tuple[list[int], list[int]]:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    completed_ids = [
        _create_terminal_run(
            connection,
            repository_id,
            RUN_STATUS_COMPLETED,
            base + timedelta(days=index),
        )
        for index in range(10)
    ]
    failed_ids = [
        _create_terminal_run(
            connection,
            repository_id,
            RUN_STATUS_FAILED,
            base + timedelta(days=20 + index),
        )
        for index in range(2)
    ]
    return completed_ids, failed_ids


def _assert_value_absent_from_database(connection: Connection, value: str) -> None:
    with _session_factory(connection)() as database_session:
        run_values = database_session.execute(
            select(
                AnalysisRun.commit_sha,
                AnalysisRun.status,
                AnalysisRun.stage,
                AnalysisRun.error_code,
                AnalysisRun.error_message,
                AnalysisRun.warnings,
            )
        ).all()
        file_values = database_session.execute(
            select(File.path, File.language, File.file_kind)
        ).all()
        finding_values = database_session.execute(
            select(
                Finding.type,
                Finding.severity,
                Finding.message,
                Finding.masked_excerpt,
            )
        ).all()
    text_values = [
        value
        for row in (*run_values, *file_values, *finding_values)
        for value in row
        if isinstance(value, str)
    ]
    text_values.extend(
        text
        for row in run_values
        for warning in (row.warnings or [])
        for text in warning.values()
        if isinstance(text, str)
    )
    assert value not in text_values


def _assert_safe_service_records(caplog: pytest.LogCaptureFixture) -> None:
    forbidden_suffixes = (
        "code",
        "state",
        "token",
        "cookie",
        "secret",
        "key",
        "verifier",
    )
    service_records = [
        record for record in caplog.records if record.name == "app.services.analysis"
    ]
    assert service_records
    allowed_fields = {
        "analysis_task_started": {
            "run_id",
            "repository_id",
            "duration_ms",
            "reason",
        },
        "analysis_task_finished": {
            "run_id",
            "repository_id",
            "outcome",
            "duration_ms",
            "reason",
            "exception_type",
        },
        "analysis_fail_transition_failed": {"run_id", "exception_type"},
    }
    for record in service_records:
        extra_fields = (
            set(record.__dict__)
            - set(logging.makeLogRecord({}).__dict__)
            - _FORMATTER_ADDED_FIELDS
        )
        assert extra_fields <= allowed_fields[record.getMessage()]
        assert all(
            not field.casefold().endswith(forbidden_suffixes) for field in extra_fields
        )
        assert _FAKE_SECRET not in repr(record.__dict__)
        assert _FAKE_TOKEN not in repr(record.__dict__)


def test_execute_analysis_run_persists_pipeline_finalizes_prunes_and_cleans(
    postgres_session: Connection,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 901)
    old_completed, old_failed = _seed_retention_history(postgres_session, repository_id)
    source, expected_sha = _local_git_repository(
        tmp_path, {"src/main.py": _complex_source()}
    )
    factory = _session_factory(postgres_session)
    run_id = create_queued_run(factory, repository_id)
    dependencies = _dependencies(
        postgres_session,
        tmp_path,
        clone=_test_clone(source),
    )
    root = dependencies.options.workspace_root
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, slot, dependencies=dependencies)

    run = _read_run(postgres_session, run_id)
    assert run.status == RUN_STATUS_COMPLETED
    assert run.stage == "cleanup"
    assert run.commit_sha == expected_sha
    assert run.started_at is not None
    assert run.completed_at is not None
    with _session_factory(postgres_session)() as database_session:
        files = database_session.scalars(
            select(File).where(File.analysis_id == run_id)
        ).all()
        findings = database_session.scalars(
            select(Finding).join(File).where(File.analysis_id == run_id)
        ).all()
    assert len(files) == 1
    assert (files[0].path, files[0].language, files[0].file_kind) == (
        "src/main.py",
        "python",
        "source",
    )
    assert files[0].complexity == 22
    findings_by_type = {finding.type: finding for finding in findings}
    assert set(findings_by_type) == {"high_complexity", "hardcoded_secret"}
    assert (
        findings_by_type["high_complexity"].severity,
        findings_by_type["high_complexity"].measured_value,
        findings_by_type["high_complexity"].threshold,
    ) == ("MEDIUM", 22, 10)
    assert (
        findings_by_type["hardcoded_secret"].severity,
        findings_by_type["hardcoded_secret"].masked_excerpt,
    ) == ("HIGH", 'API_TOKEN = "[REDACTED]"')
    _assert_value_absent_from_database(postgres_session, _FAKE_SECRET)
    assert _FAKE_SECRET not in caplog.text
    assert not (root / f"run-{run_id}").exists()
    assert [
        event.getMessage()
        for event in caplog.records
        if event.name == "app.services.analysis"
    ] == [
        "analysis_task_started",
        "analysis_task_finished",
    ]
    _assert_safe_service_records(caplog)
    assert str(tmp_path) not in caplog.text
    assert 'API_TOKEN = "[REDACTED]"' not in caplog.text

    completed_order = _newest_ids(
        _read_runs(postgres_session, repository_id), RUN_STATUS_COMPLETED
    )
    failed_order = _newest_ids(
        _read_runs(postgres_session, repository_id), RUN_STATUS_FAILED
    )
    assert completed_order == [run_id, *reversed(old_completed[-9:])]
    assert failed_order == [old_failed[-1]]
    replacement = capacity.try_acquire()
    assert replacement is not None
    replacement.release()


def test_pipeline_precheck_failure_is_finalized_and_retention_runs(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository_id = _create_repository(postgres_session, 902)
    _seed_retention_history(postgres_session, repository_id)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)

    def fail_precheck(*args, **kwargs):
        del args, kwargs
        raise GitHubTransportError()

    prune_calls: list[tuple[object, int]] = []
    real_prune = analysis._prune_runs

    def recording_prune(factory, selected_repository_id: int) -> None:
        prune_calls.append((factory, selected_repository_id))
        real_prune(factory, selected_repository_id)

    monkeypatch.setattr(analysis, "_prune_runs", recording_prune)
    dependencies = _dependencies(postgres_session, tmp_path, precheck=fail_precheck)

    execute_analysis_run(run_id, None, dependencies=dependencies)

    run = _read_run(postgres_session, run_id)
    assert (run.status, run.error_code, run.error_message, run.stage) == (
        RUN_STATUS_FAILED,
        "repo_unavailable",
        "Unable to retrieve repository.",
        "cloning",
    )
    assert len(prune_calls) == 1
    assert prune_calls[0][1] == repository_id
    assert (
        len(
            _newest_ids(
                _read_runs(postgres_session, repository_id), RUN_STATUS_COMPLETED
            )
        )
        == 10
    )
    assert _newest_ids(
        _read_runs(postgres_session, repository_id), RUN_STATUS_FAILED
    ) == [run_id]


def test_run_state_conflict_skips_pipeline_and_releases_slot(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 903)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)
    transition_run_status(
        run_id,
        RUN_STATUS_QUEUED,
        RUN_STATUS_FAILED,
        session_factory=_session_factory(postgres_session),
    )
    monkeypatch.setattr(
        analysis,
        "run_pipeline",
        lambda *args, **kwargs: pytest.fail("pipeline ran after a status conflict"),
    )
    dependencies = _dependencies(postgres_session, tmp_path)
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, slot, dependencies=dependencies)

    assert _read_run(postgres_session, run_id).status == RUN_STATUS_FAILED
    finish = next(
        record
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    )
    assert finish.outcome == "conflict"
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_finalize_false_does_not_prune_and_releases_slot(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 904)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)
    dependencies = _dependencies(
        postgres_session,
        tmp_path,
        clone=lambda target, run_dir, **kwargs: (
            (run_dir / "repository").mkdir(),
            (run_dir / "repository" / "main.py").write_text("value = 1\n"),
            "a" * 40,
        )[-1],
    )
    monkeypatch.setattr(analysis, "_finalize_run", lambda *args, **kwargs: False)
    monkeypatch.setattr(
        analysis,
        "_prune_runs",
        lambda *args, **kwargs: pytest.fail(
            "retention ran after finalize returned False"
        ),
    )
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, slot, dependencies=dependencies)

    assert _read_run(postgres_session, run_id).status == RUN_STATUS_RUNNING
    finish = next(
        record
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    )
    assert finish.outcome == "finalize_failed"
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_unexpected_pipeline_exception_fails_run_without_raising(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 905)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)

    def fail_pipeline(*args, **kwargs):
        del args, kwargs
        raise RuntimeError("sensitive exception detail")

    monkeypatch.setattr(analysis, "run_pipeline", fail_pipeline)
    dependencies = _dependencies(postgres_session, tmp_path)
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, slot, dependencies=dependencies)

    run = _read_run(postgres_session, run_id)
    assert (run.status, run.error_code, run.error_message) == (
        RUN_STATUS_FAILED,
        "analysis_failed",
        "Repository analysis failed.",
    )
    assert "sensitive exception detail" not in caplog.text
    finished = next(
        record
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    )
    assert finished.exception_type == "RuntimeError"
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_missing_run_and_none_slot_are_supported(
    postgres_session: Connection,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    dependencies = _dependencies(postgres_session, tmp_path)
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(999_999_999, slot, dependencies=dependencies)
    execute_analysis_run(999_999_998, None, dependencies=dependencies)

    outcomes = [
        record.outcome
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    ]
    assert outcomes == ["failed", "failed"]
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_dependency_build_failure_does_not_escape_or_leak_capacity(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def fail_build():
        raise RuntimeError("sensitive dependency details")

    monkeypatch.setattr(analysis, "build_production_dependencies", fail_build)
    monkeypatch.setattr(analysis, "_fail_with_production_session", lambda run_id: None)
    capacity = AnalysisCapacity(1)
    slot = capacity.try_acquire()
    assert slot is not None
    caplog.set_level(logging.INFO)

    execute_analysis_run(41, slot)

    assert "sensitive dependency details" not in caplog.text
    finished = next(
        record
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    )
    assert (finished.outcome, finished.exception_type) == ("error", "RuntimeError")
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_production_dependencies_keep_token_in_closure_and_clone_is_production_safe(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 906)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)
    settings = SimpleNamespace(
        GITHUB_PUBLIC_API_TOKEN=_FAKE_TOKEN,
        TEMP_CLONE_DIR=tmp_path / "production-workspaces",
        STATIC_COMPLEXITY_THRESHOLD=10,
        STATIC_FUNCTION_LOC_THRESHOLD=50,
        STATIC_FILE_LOC_THRESHOLD=500,
        STATIC_IMPORTS_THRESHOLD=20,
        MAX_SOURCE_FILE_SIZE_BYTES=1_048_576,
        MAX_REPO_SIZE_MB=50,
        MAX_SOURCE_FILES=1_000,
        ANALYSIS_TIMEOUT_SECONDS=300,
        CLONE_TIMEOUT_SECONDS=120,
    )
    target = CloneTarget(10_906, "reported-owner", "reported-name", 1)
    observed_tokens: list[str] = []
    clone_arguments: list[dict[str, object]] = []
    clone_identities: list[tuple[str, str]] = []

    def fake_precheck(
        stored_github_repo_id: int,
        stored_owner: str,
        stored_name: str,
        access_token: str,
        *,
        max_repo_size_mb: int,
    ) -> CloneTarget:
        del stored_github_repo_id, stored_owner, stored_name, max_repo_size_mb
        observed_tokens.append(access_token)
        return target

    def fake_clone_helper(target_arg, run_dir, **kwargs) -> str:
        clone_identities.append((target_arg.owner, target_arg.name))
        clone_arguments.append(dict(kwargs))
        repository_path = run_dir / "repository"
        repository_path.mkdir()
        (repository_path / "main.py").write_text("value = 1\n", encoding="utf-8")
        return "b" * 40

    monkeypatch.setattr(analysis, "get_clone_target", fake_precheck)
    monkeypatch.setattr(analysis, "clone_repository", fake_clone_helper)
    dependencies = build_production_dependencies(
        settings_override=settings,
        session_factory_override=_session_factory(postgres_session),
    )
    assert _FAKE_TOKEN not in repr(dependencies)
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, None, dependencies=dependencies)

    assert observed_tokens == [_FAKE_TOKEN]
    assert clone_identities == [("reported-owner", "reported-name")]
    assert clone_arguments
    assert all("test_source_override" not in arguments for arguments in clone_arguments)
    _assert_value_absent_from_database(postgres_session, _FAKE_TOKEN)
    assert _FAKE_TOKEN not in caplog.text
    _assert_safe_service_records(caplog)
    assert _read_run(postgres_session, run_id).status == RUN_STATUS_COMPLETED


def test_missing_repository_snapshot_is_handled(
    postgres_session: Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository_id = _create_repository(postgres_session, 907)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)
    monkeypatch.setattr(analysis, "_load_run_repository", lambda *args: None)
    dependencies = _dependencies(postgres_session, tmp_path)

    execute_analysis_run(run_id, None, dependencies=dependencies)

    assert _read_run(postgres_session, run_id).status == RUN_STATUS_FAILED


def test_service_events_use_only_the_sanitized_structured_fields(
    postgres_session: Connection,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repository_id = _create_repository(postgres_session, 908)
    run_id = create_queued_run(_session_factory(postgres_session), repository_id)
    dependencies = _dependencies(
        postgres_session,
        tmp_path,
        precheck=lambda *args, **kwargs: (_ for _ in ()).throw(GitHubTransportError()),
    )
    caplog.set_level(logging.INFO)

    execute_analysis_run(run_id, None, dependencies=dependencies)

    _assert_safe_service_records(caplog)
    finish = next(
        record
        for record in caplog.records
        if record.name == "app.services.analysis"
        and record.getMessage() == "analysis_task_finished"
    )
    assert {
        "run_id",
        "repository_id",
        "outcome",
        "duration_ms",
        "reason",
    }.issubset(finish.__dict__)
