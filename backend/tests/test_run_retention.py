"""Analysis-run retention behavior against the PostgreSQL test database."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import (
    AnalysisRun,
    File,
    Finding,
    GitFileStats,
    Repository,
    RepositoryGitMonth,
    RepositoryGitStats,
    StageOutcome,
    User,
)
from app.database.run_retention import (
    KEEP_COMPLETED_RUNS,
    KEEP_FAILED_RUNS,
    RetentionResult,
    prune_runs,
)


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


def _create_run(
    connection: Connection,
    repository_id: int,
    status: str,
    created_at: datetime,
    *,
    with_finding: bool = False,
    with_git_data: bool = False,
) -> int:
    with _session_factory(connection)() as database_session:
        run = AnalysisRun(
            repository_id=repository_id,
            status=status,
            created_at=created_at,
        )
        if with_finding or with_git_data:
            file = File(
                analysis=run,
                path="src/example.py",
                language="python",
                file_kind="source",
                loc=5,
                functions=1,
                classes=0,
                imports=1,
                complexity=2,
            )
            if with_git_data:
                GitFileStats(
                    file=file,
                    commit_count=1,
                    lines_added=1,
                    lines_removed=0,
                    contributors=1,
                    recent_commits=1,
                    modification_frequency=1.0,
                    first_commit_at=created_at,
                )
            if with_finding:
                Finding(
                    file=file,
                    type="complexity",
                    severity="LOW",
                    line=2,
                    message="Example finding",
                )
        if with_git_data:
            repository_stats = RepositoryGitStats(
                analysis=run,
                commits_processed=1,
                commits_available=1,
                contributors=1,
                files_changed=1,
                history_truncated=False,
            )
            RepositoryGitMonth(
                repository_stats=repository_stats,
                year=created_at.year,
                month=created_at.month,
                commit_count=1,
            )
            StageOutcome(
                analysis=run,
                stage="git_history",
                outcome="completed",
            )
        database_session.add(run)
        database_session.flush()
        run_id = run.id
        database_session.commit()
    return run_id


def _read_runs(
    connection: Connection,
    repository_id: int,
) -> list[tuple[int, str, datetime]]:
    with _session_factory(connection)() as database_session:
        rows = database_session.execute(
            select(AnalysisRun.id, AnalysisRun.status, AnalysisRun.created_at).where(
                AnalysisRun.repository_id == repository_id
            )
        ).all()
    return [(row.id, row.status, row.created_at) for row in rows]


def _newest_ids(runs: list[tuple[int, str, datetime]]) -> list[int]:
    ordered = sorted(runs, key=lambda run: (run[2], run[0]), reverse=True)
    return [run[0] for run in ordered]


def _child_counts(connection: Connection, run_id: int) -> tuple[int, int]:
    with _session_factory(connection)() as database_session:
        file_count = database_session.scalar(
            select(func.count()).select_from(File).where(File.analysis_id == run_id)
        )
        finding_count = database_session.scalar(
            select(func.count())
            .select_from(Finding)
            .join(File)
            .where(File.analysis_id == run_id)
        )
    return file_count or 0, finding_count or 0


def _git_child_counts(connection: Connection, run_id: int) -> tuple[int, int, int, int]:
    with _session_factory(connection)() as database_session:
        file_stats_count = database_session.scalar(
            select(func.count())
            .select_from(GitFileStats)
            .join(File)
            .where(File.analysis_id == run_id)
        )
        repository_stats_count = database_session.scalar(
            select(func.count())
            .select_from(RepositoryGitStats)
            .where(RepositoryGitStats.analysis_id == run_id)
        )
        month_count = database_session.scalar(
            select(func.count())
            .select_from(RepositoryGitMonth)
            .where(RepositoryGitMonth.analysis_id == run_id)
        )
        outcome_count = database_session.scalar(
            select(func.count())
            .select_from(StageOutcome)
            .where(StageOutcome.analysis_id == run_id)
        )
    return (
        file_stats_count or 0,
        repository_stats_count or 0,
        month_count or 0,
        outcome_count or 0,
    )


def test_eleventh_completed_run_prunes_oldest_and_cascades_and_is_idempotent(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 901)
    first_created = datetime(2026, 1, 1, tzinfo=UTC)
    runs = [
        (
            _create_run(
                postgres_session,
                repository_id,
                "completed",
                first_created + timedelta(minutes=minute),
                with_finding=True,
                with_git_data=True,
            ),
            first_created + timedelta(minutes=minute),
        )
        for minute in range(11)
    ]
    expected_order = [
        run_id
        for run_id, _ in sorted(runs, key=lambda run: (run[1], run[0]), reverse=True)
    ]
    assert _newest_ids(_read_runs(postgres_session, repository_id)) == expected_order

    result = prune_runs(_session_factory(postgres_session), repository_id)

    assert result == RetentionResult(deleted_completed_runs=1, deleted_failed_runs=0)
    assert (
        _newest_ids(_read_runs(postgres_session, repository_id))
        == expected_order[:KEEP_COMPLETED_RUNS]
    )
    assert _child_counts(postgres_session, expected_order[KEEP_COMPLETED_RUNS]) == (
        0,
        0,
    )
    assert _git_child_counts(postgres_session, expected_order[KEEP_COMPLETED_RUNS]) == (
        0,
        0,
        0,
        0,
    )
    assert all(
        _child_counts(postgres_session, run_id) == (1, 1)
        for run_id in expected_order[:KEEP_COMPLETED_RUNS]
    )
    assert all(
        _git_child_counts(postgres_session, run_id) == (1, 1, 1, 1)
        for run_id in expected_order[:KEEP_COMPLETED_RUNS]
    )

    second_result = prune_runs(_session_factory(postgres_session), repository_id)
    assert second_result == RetentionResult(0, 0)


def test_failed_runs_have_separate_retention_from_completed_runs(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 902)
    first_created = datetime(2026, 2, 1, tzinfo=UTC)
    completed = [
        (
            _create_run(
                postgres_session,
                repository_id,
                "completed",
                first_created + timedelta(minutes=minute),
            ),
            first_created + timedelta(minutes=minute),
        )
        for minute in range(10)
    ]
    failed = [
        (
            _create_run(
                postgres_session,
                repository_id,
                "failed",
                first_created + timedelta(days=1, minutes=minute),
            ),
            first_created + timedelta(days=1, minutes=minute),
        )
        for minute in range(4)
    ]
    expected_completed = [
        run_id
        for run_id, _ in sorted(
            completed, key=lambda run: (run[1], run[0]), reverse=True
        )
    ]
    expected_failed = [
        run_id
        for run_id, _ in sorted(failed, key=lambda run: (run[1], run[0]), reverse=True)
    ]
    runs_before = _read_runs(postgres_session, repository_id)
    assert (
        _newest_ids([run for run in runs_before if run[1] == "completed"])
        == expected_completed
    )
    assert _newest_ids([run for run in runs_before if run[1] == "failed"]) == (
        expected_failed
    )

    result = prune_runs(_session_factory(postgres_session), repository_id)

    assert result == RetentionResult(
        deleted_completed_runs=0,
        deleted_failed_runs=len(failed) - KEEP_FAILED_RUNS,
    )
    runs_after = _read_runs(postgres_session, repository_id)
    assert (
        _newest_ids([run for run in runs_after if run[1] == "completed"])
        == expected_completed
    )
    assert (
        _newest_ids([run for run in runs_after if run[1] == "failed"])
        == (expected_failed[:KEEP_FAILED_RUNS])
    )


def test_fewer_than_retention_limits_deletes_nothing(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 903)
    created = datetime(2026, 3, 1, tzinfo=UTC)
    for minute in range(KEEP_COMPLETED_RUNS - 1):
        _create_run(
            postgres_session,
            repository_id,
            "completed",
            created + timedelta(minutes=minute),
        )
    _create_run(
        postgres_session,
        repository_id,
        "failed",
        created + timedelta(days=1),
    )
    before = _read_runs(postgres_session, repository_id)

    result = prune_runs(_session_factory(postgres_session), repository_id)

    assert result == RetentionResult(0, 0)
    assert sorted(_read_runs(postgres_session, repository_id)) == sorted(before)


def test_queued_and_running_runs_are_never_deleted(
    postgres_session: Connection,
) -> None:
    created = datetime(2026, 4, 1, tzinfo=UTC)
    for identity, status in ((904, "queued"), (909, "running")):
        repository_id = _create_repository(postgres_session, identity)
        _create_run(postgres_session, repository_id, status, created)
        before = _read_runs(postgres_session, repository_id)

        result = prune_runs(_session_factory(postgres_session), repository_id)

        assert result == RetentionResult(0, 0)
        assert sorted(_read_runs(postgres_session, repository_id)) == sorted(before)


def test_another_repository_runs_are_untouched(
    postgres_session: Connection,
) -> None:
    target_repository_id = _create_repository(postgres_session, 905)
    other_repository_id = _create_repository(postgres_session, 906)
    created = datetime(2026, 5, 1, tzinfo=UTC)
    for minute in range(11):
        _create_run(
            postgres_session,
            target_repository_id,
            "completed",
            created + timedelta(minutes=minute),
        )
    other_run_ids = [
        _create_run(
            postgres_session,
            other_repository_id,
            status,
            created + timedelta(minutes=minute),
        )
        for minute, status in enumerate(("completed", "completed", "failed", "queued"))
    ]
    other_before = _read_runs(postgres_session, other_repository_id)
    expected_other_order = [
        run_id
        for run_id, _ in sorted(
            [
                (run_id, created + timedelta(minutes=minute))
                for minute, run_id in enumerate(other_run_ids)
            ],
            key=lambda run: (run[1], run[0]),
            reverse=True,
        )
    ]
    assert _newest_ids(other_before) == expected_other_order

    result = prune_runs(_session_factory(postgres_session), target_repository_id)

    assert result == RetentionResult(1, 0)
    assert sorted(_read_runs(postgres_session, other_repository_id)) == sorted(
        other_before
    )


def test_created_at_ties_use_descending_run_id(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 907)
    created = datetime(2026, 6, 1, tzinfo=UTC)
    run_ids = [
        _create_run(postgres_session, repository_id, "completed", created)
        for _ in range(12)
    ]
    expected_order = sorted(run_ids, reverse=True)
    assert _newest_ids(_read_runs(postgres_session, repository_id)) == expected_order

    result = prune_runs(_session_factory(postgres_session), repository_id)

    assert result == RetentionResult(2, 0)
    assert (
        _newest_ids(_read_runs(postgres_session, repository_id))
        == (expected_order[:KEEP_COMPLETED_RUNS])
    )


def test_pruning_locks_the_repository_row(postgres_session: Connection) -> None:
    repository_id = _create_repository(postgres_session, 908)
    statements: list[str] = []

    def capture_statement(
        connection: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        statements.append(statement)

    event.listen(postgres_session, "before_cursor_execute", capture_statement)
    try:
        result = prune_runs(_session_factory(postgres_session), repository_id)
    finally:
        event.remove(postgres_session, "before_cursor_execute", capture_statement)

    assert result == RetentionResult(0, 0)
    assert any(
        "FOR UPDATE" in statement.upper() and "REPOSITORIES" in statement.upper()
        for statement in statements
    )


def test_pruning_failure_returns_none_and_logs_only_exception_class(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FailingSessionFactory:
        def begin(self) -> None:
            raise RuntimeError("sensitive failure text")

    with caplog.at_level(logging.WARNING, logger="app.database.run_retention"):
        result = prune_runs(FailingSessionFactory(), 123)  # type: ignore[arg-type]

    assert result is None
    records = [
        record
        for record in caplog.records
        if record.name == "app.database.run_retention"
    ]
    assert len(records) == 1
    assert records[0].getMessage() == "Run retention failed (RuntimeError)"
    assert "sensitive" not in records[0].getMessage()
    assert records[0].exc_info is None


@pytest.mark.parametrize(
    ("name", "value", "error_type"),
    [
        ("keep_completed", True, TypeError),
        ("keep_completed", "1", TypeError),
        ("keep_completed", -1, ValueError),
        ("keep_failed", False, TypeError),
        ("keep_failed", 1.5, TypeError),
        ("keep_failed", -1, ValueError),
    ],
)
def test_invalid_keep_counts_are_rejected(
    name: str,
    value: object,
    error_type: type[Exception],
) -> None:
    class UnusedSessionFactory:
        def begin(self) -> None:
            raise AssertionError("Invalid input reached the database.")

    with pytest.raises(error_type):
        prune_runs(
            UnusedSessionFactory(),
            123,
            **{name: value},  # type: ignore[arg-type]
        )
