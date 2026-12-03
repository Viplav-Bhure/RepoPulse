"""Analysis service capacity, queued-run, and option-mapping tests."""

import logging
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.pipeline import PipelineOptions
from app.analyzer.static_rules import StaticThresholds
from app.database.models import AnalysisRun, Repository, User
from app.database.run_states import RUN_STATUS_FAILED, RUN_STATUS_RUNNING
from app.services.analysis import (
    ActiveRunError,
    AnalysisCapacity,
    create_queued_run,
    fail_active_run,
    fail_queued_run,
    get_analysis_capacity,
    pipeline_options_from_settings,
)


def _transition_run_status(
    run_id: int,
    expected_status: str,
    new_status: str,
    *,
    session_factory: sessionmaker[Session],
) -> None:
    from app.database.run_lifecycle import transition_run_status

    transition_run_status(
        run_id,
        expected_status,
        new_status,
        session_factory=session_factory,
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


def _read_run(connection: Connection, run_id: int) -> AnalysisRun:
    with _session_factory(connection)() as database_session:
        return database_session.execute(
            select(AnalysisRun).where(AnalysisRun.id == run_id)
        ).scalar_one()


def test_capacity_rejects_at_limit_and_accepts_after_release() -> None:
    capacity = AnalysisCapacity(2)
    first = capacity.try_acquire()
    second = capacity.try_acquire()

    assert first is not None
    assert second is not None
    assert capacity.try_acquire() is None

    first.release()
    third = capacity.try_acquire()
    assert third is not None

    second.release()
    third.release()
    available = capacity.try_acquire()
    assert available is not None
    available.release()


@pytest.mark.parametrize("limit", [0, -1, True, 1.5])
def test_capacity_rejects_invalid_limits(limit: object) -> None:
    with pytest.raises(ValueError, match="limit must be a positive integer"):
        AnalysisCapacity(limit)  # type: ignore[arg-type]


def test_releasing_stale_slot_does_not_free_new_holder_capacity() -> None:
    capacity = AnalysisCapacity(1)
    stale = capacity.try_acquire()
    assert stale is not None
    stale.release()

    current = capacity.try_acquire()
    assert current is not None
    stale.release()
    stale.release()

    assert capacity.try_acquire() is None
    current.release()
    available = capacity.try_acquire()
    assert available is not None
    available.release()


def test_capacity_never_exceeds_limit_under_thread_contention() -> None:
    capacity = AnalysisCapacity(2)
    worker_count = 16
    start_barrier = threading.Barrier(worker_count + 1)
    release_holders = threading.Event()
    lock = threading.Lock()
    acquired = []
    errors: list[BaseException] = []
    active_count = 0
    maximum_active = 0

    def worker() -> None:
        nonlocal active_count, maximum_active
        slot = None
        try:
            slot = capacity.try_acquire()
            if slot is not None:
                with lock:
                    acquired.append(slot)
                    active_count += 1
                    maximum_active = max(maximum_active, active_count)
            start_barrier.wait(timeout=5)
            if slot is not None:
                release_holders.wait(timeout=5)
                with lock:
                    active_count -= 1
                slot.release()
        except BaseException as error:
            with lock:
                errors.append(error)
            release_holders.set()
            if slot is not None:
                slot.release()

    workers = [threading.Thread(target=worker) for _ in range(worker_count)]
    for thread in workers:
        thread.start()

    try:
        start_barrier.wait(timeout=5)
        assert len(acquired) == 2
        assert maximum_active == 2
        assert capacity.try_acquire() is None
    finally:
        release_holders.set()
        for thread in workers:
            thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in workers)
    assert errors == []
    assert active_count == 0


def test_get_analysis_capacity_returns_one_lazily_built_process_guard() -> None:
    first = get_analysis_capacity()
    second = get_analysis_capacity()

    assert first is second
    slot = first.try_acquire()
    assert slot is not None
    slot.release()


def test_create_queued_run_enforces_active_run_constraint(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 1101)
    factory = _session_factory(postgres_session)

    first_run_id = create_queued_run(factory, repository_id)
    first_run = _read_run(postgres_session, first_run_id)
    assert first_run.status == "queued"

    with pytest.raises(ActiveRunError):
        create_queued_run(factory, repository_id)

    _transition_run_status(
        first_run_id,
        "queued",
        RUN_STATUS_FAILED,
        session_factory=factory,
    )
    second_run_id = create_queued_run(factory, repository_id)
    assert _read_run(postgres_session, second_run_id).status == "queued"


def test_create_queued_run_reraises_unrelated_integrity_error(
    postgres_session: Connection,
) -> None:
    factory = _session_factory(postgres_session)
    with pytest.raises(IntegrityError) as error:
        create_queued_run(factory, 99_999_999)

    assert not isinstance(error.value, ActiveRunError)
    assert (
        error.value.orig.diag.constraint_name
        == "fk_analysis_runs_repository_id_repositories"
    )


def test_fail_queued_and_active_runs_only_change_nonterminal_rows(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 1102)
    factory = _session_factory(postgres_session)

    queued_run_id = create_queued_run(factory, repository_id)
    assert fail_queued_run(factory, queued_run_id)
    queued_run = _read_run(postgres_session, queued_run_id)
    assert queued_run.status == RUN_STATUS_FAILED
    assert queued_run.error_code == "analysis_failed"
    assert queued_run.error_message == "Repository analysis failed."
    assert not fail_queued_run(factory, queued_run_id)

    running_run_id = create_queued_run(factory, repository_id)
    _transition_run_status(
        running_run_id,
        "queued",
        RUN_STATUS_RUNNING,
        session_factory=factory,
    )
    assert not fail_queued_run(factory, running_run_id)
    assert fail_active_run(factory, running_run_id)
    running_run = _read_run(postgres_session, running_run_id)
    assert running_run.status == RUN_STATUS_FAILED
    assert running_run.error_code == "analysis_failed"
    assert running_run.error_message == "Repository analysis failed."

    terminal_run_id = create_queued_run(factory, repository_id)
    _transition_run_status(
        terminal_run_id,
        "queued",
        RUN_STATUS_FAILED,
        session_factory=factory,
    )
    assert not fail_active_run(factory, terminal_run_id)
    assert _read_run(postgres_session, terminal_run_id).status == RUN_STATUS_FAILED


def test_fail_active_run_tries_queued_after_running_conflict(
    postgres_session: Connection,
) -> None:
    repository_id = _create_repository(postgres_session, 1103)
    factory = _session_factory(postgres_session)
    run_id = create_queued_run(factory, repository_id)

    assert fail_active_run(factory, run_id)
    assert _read_run(postgres_session, run_id).status == RUN_STATUS_FAILED


def test_fail_active_run_swallows_factory_errors_and_logs_class_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FailingFactory:
        def begin(self) -> None:
            raise RuntimeError("sensitive exception detail")

    caplog.set_level(logging.ERROR, logger="app.services.analysis")
    assert not fail_active_run(FailingFactory(), 17)  # type: ignore[arg-type]

    records = [
        record for record in caplog.records if record.name == "app.services.analysis"
    ]
    assert len(records) == 2
    assert all(record.exception_type == "RuntimeError" for record in records)
    assert all(
        "sensitive exception detail" not in record.getMessage() for record in records
    )
    assert all(record.exc_info is None for record in records)


def test_pipeline_options_from_settings_maps_every_pipeline_field(
    tmp_path: Path,
) -> None:
    settings = SimpleNamespace(
        TEMP_CLONE_DIR=tmp_path,
        STATIC_COMPLEXITY_THRESHOLD=0,
        STATIC_FUNCTION_LOC_THRESHOLD=51,
        STATIC_FILE_LOC_THRESHOLD=501,
        STATIC_IMPORTS_THRESHOLD=21,
        MAX_SOURCE_FILE_SIZE_BYTES=1_048_576,
        MAX_REPO_SIZE_MB=50,
        MAX_SOURCE_FILES=1_000,
        ANALYSIS_TIMEOUT_SECONDS=300,
        CLONE_TIMEOUT_SECONDS=120,
    )

    options = pipeline_options_from_settings(settings)

    assert options == PipelineOptions(
        workspace_root=tmp_path,
        thresholds=StaticThresholds(
            complexity=0,
            function_loc=51,
            file_loc=501,
            imports=21,
        ),
        max_source_file_size_bytes=1_048_576,
        max_repo_size_mb=50,
        max_source_files=1_000,
        analysis_timeout_seconds=300,
        clone_timeout_seconds=120,
    )
