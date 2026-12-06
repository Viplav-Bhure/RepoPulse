"""PostgreSQL-backed tests for repository analysis start and status routes."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.pipeline import PipelineOptions
from app.auth.session import SESSION_COOKIE_NAME, create_session
from app.database.models import AnalysisRun, Repository, User
from app.database.run_states import (
    RUN_STATUS_COMPLETED,
    RUN_STATUS_FAILED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
)
from app.github.clone import CloneTarget, clone_repository
from app.github.workspace import cleanup_run_dir, create_run_dir, read_source_file
from app.repositories import analysis_routes
from app.services.analysis import (
    AnalysisCapacity,
    AnalysisDependencies,
    CapacitySlot,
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
_STATUS_KEYS = {
    "run_id",
    "status",
    "stage",
    "warnings",
    "error_code",
    "error_message",
    "created_at",
    "started_at",
    "completed_at",
    "commit_sha",
}


def _session_factory(connection: Connection) -> sessionmaker[Session]:
    return sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
    )


def _create_repository(
    connection: Connection,
    *,
    identity: int,
    name: str | None = None,
    default_branch: str | None = "main",
    is_archived: bool = False,
    is_available: bool = True,
) -> tuple[int, str]:
    with _session_factory(connection)() as database_session:
        user = User(
            github_user_id=identity,
            username=f"route-user-{identity}",
            email=None,
        )
        database_session.add(user)
        database_session.flush()
        repository = Repository(
            user_id=user.id,
            github_repo_id=identity + 10_000,
            name=name or f"route-repo-{identity}",
            owner=f"route-user-{identity}",
            default_branch=default_branch,
            is_archived=is_archived,
            is_available=is_available,
        )
        database_session.add(repository)
        database_session.flush()
        repository_id = repository.id
        token = create_session(database_session, user.id).value
        database_session.commit()
    return repository_id, token


def _login(client: TestClient, token: str) -> None:
    client.cookies.set(SESSION_COOKIE_NAME, token)


def _read_run(connection: Connection, run_id: int) -> dict[str, Any]:
    with _session_factory(connection)() as database_session:
        run = database_session.get(AnalysisRun, run_id)
        assert run is not None
        return {
            "id": run.id,
            "status": run.status,
            "stage": run.stage,
            "error_code": run.error_code,
            "error_message": run.error_message,
            "warnings": run.warnings,
            "created_at": run.created_at,
            "started_at": run.started_at,
            "completed_at": run.completed_at,
            "commit_sha": run.commit_sha,
        }


def _run_count(connection: Connection, repository_id: int) -> int:
    with _session_factory(connection)() as database_session:
        return (
            database_session.scalar(
                select(func.count())
                .select_from(AnalysisRun)
                .where(AnalysisRun.repository_id == repository_id)
            )
            or 0
        )


@pytest.fixture
def route_client(
    postgres_session: Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[
    tuple[TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]],
    None,
    None,
]:
    from app.database.session import get_db
    from app.main import app

    capacity = AnalysisCapacity(1)
    calls: list[tuple[int, CapacitySlot | None]] = []

    def override_get_db() -> Generator[Session, None, None]:
        database_session = _session_factory(postgres_session)()
        try:
            yield database_session
        finally:
            # Commit releases this savepoint so nested-session writes survive.
            # That keeps route assertions meaningful after request teardown.
            try:
                database_session.commit()
            finally:
                database_session.close()

    def stub_runner(run_id: int, slot: CapacitySlot | None) -> None:
        calls.append((run_id, slot))
        assert slot is not None
        slot.release()

    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    monkeypatch.setitem(
        app.dependency_overrides,
        analysis_routes.get_analysis_capacity,
        lambda: capacity,
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        analysis_routes.get_analysis_session_factory,
        lambda: _session_factory(postgres_session),
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        analysis_routes.get_analysis_runner,
        lambda: stub_runner,
    )

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, capacity, calls


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/repositories/1/analysis"),
        ("post", "/repositories/1/analyze"),
    ],
)
def test_analysis_routes_require_authentication(
    method: str,
    path: str,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client

    response = getattr(client, method)(
        path,
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}


@pytest.mark.parametrize(
    ("method", "suffix"),
    [("get", "analysis"), ("post", "analyze")],
)
def test_non_owned_and_missing_repository_have_identical_404(
    method: str,
    suffix: str,
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client
    _, owner_token = _create_repository(postgres_session, identity=1201)
    other_repository_id, _ = _create_repository(postgres_session, identity=1202)
    _login(client, owner_token)
    headers = {"Origin": "http://localhost:3000"}

    if method == "get":
        other_response = client.get(f"/repositories/{other_repository_id}/{suffix}")
        missing_response = client.get(f"/repositories/999999/{suffix}")
    else:
        other_response = client.post(
            f"/repositories/{other_repository_id}/{suffix}", headers=headers
        )
        missing_response = client.post(
            f"/repositories/999999/{suffix}", headers=headers
        )

    assert other_response.status_code == missing_response.status_code == 404
    assert other_response.json() == missing_response.json()


@pytest.mark.parametrize("origin", [None, "https://untrusted.example.test"])
def test_analyze_rejects_missing_or_wrong_origin_without_run_or_slot(
    origin: str | None,
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1203)
    _login(client, token)
    headers = {} if origin is None else {"Origin": origin}

    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers=headers,
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Request origin is not allowed."}
    assert _run_count(postgres_session, repository_id) == 0
    available_slot = capacity.try_acquire()
    assert available_slot is not None
    available_slot.release()
    accepted = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )
    assert accepted.status_code == 202
    assert _run_count(postgres_session, repository_id) == 1


@pytest.mark.parametrize(
    ("identity", "repository_options"),
    [
        (1204, {"is_archived": True}),
        (1205, {"default_branch": None}),
        (1206, {"default_branch": "   "}),
        (1207, {"is_available": False}),
    ],
)
def test_analyze_rejects_ineligible_repositories_without_run_or_slot(
    identity: int,
    repository_options: dict[str, object],
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(
        postgres_session,
        identity=identity,
        **repository_options,
    )
    _login(client, token)

    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "repository_not_analyzable"}
    assert _run_count(postgres_session, repository_id) == 0
    available_slot = capacity.try_acquire()
    assert available_slot is not None
    available_slot.release()
    with _session_factory(postgres_session)() as database_session:
        repository = database_session.get(Repository, repository_id)
        assert repository is not None
        repository.is_archived = False
        repository.default_branch = "main"
        repository.is_available = True
        database_session.commit()
    accepted = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )
    assert accepted.status_code == 202
    assert _run_count(postgres_session, repository_id) == 1


def test_analyze_returns_capacity_error_without_creating_run(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1208)
    _login(client, token)
    held_slot = capacity.try_acquire()
    assert held_slot is not None

    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 429
    assert response.json() == {"detail": "analysis_capacity"}
    assert _run_count(postgres_session, repository_id) == 0
    assert capacity.try_acquire() is None
    held_slot.release()
    accepted = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )
    assert accepted.status_code == 202
    assert _run_count(postgres_session, repository_id) == 1


def test_active_run_conflict_releases_newly_acquired_slot(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1209)
    with _session_factory(postgres_session)() as database_session:
        database_session.add(
            AnalysisRun(repository_id=repository_id, status=RUN_STATUS_QUEUED)
        )
        database_session.commit()
    _login(client, token)

    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "analysis_in_progress"}
    assert _run_count(postgres_session, repository_id) == 1
    available_slot = capacity.try_acquire()
    assert available_slot is not None
    available_slot.release()


def test_analyze_returns_202_and_stub_runner_receives_run_and_slot(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, calls = route_client
    repository_id, token = _create_repository(postgres_session, identity=1210)
    _login(client, token)

    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 202
    run_id = response.json()["run_id"]
    assert response.json() == {"run_id": run_id, "status": "queued"}
    assert len(calls) == 1
    assert calls[0][0] == run_id
    assert calls[0][1] is not None
    assert _read_run(postgres_session, run_id)["status"] == RUN_STATUS_QUEUED


def test_add_task_failure_fails_run_and_releases_slot(
    postgres_session: Connection,
    monkeypatch: pytest.MonkeyPatch,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1211)
    _login(client, token)

    def fail_add_task(
        _background_tasks: BackgroundTasks,
        *_args: object,
        **_kwargs: object,
    ) -> None:
        raise RuntimeError("private scheduling detail")

    monkeypatch.setattr(BackgroundTasks, "add_task", fail_add_task)
    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "analysis_failed"}
    assert "private scheduling detail" not in response.text
    with _session_factory(postgres_session)() as database_session:
        run = database_session.scalar(
            select(AnalysisRun).where(AnalysisRun.repository_id == repository_id)
        )
        assert run is not None
        assert run.status == RUN_STATUS_FAILED
        assert run.error_code == "analysis_failed"
    available_slot = capacity.try_acquire()
    assert available_slot is not None
    available_slot.release()


def test_unrelated_integrity_error_returns_generic_500_and_releases_slot(
    postgres_session: Connection,
    monkeypatch: pytest.MonkeyPatch,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, capacity, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1212)
    _login(client, token)
    original_create_queued_run = analysis_routes.create_queued_run

    def fail_create(_session_factory: object, _repository_id: int) -> int:
        raise IntegrityError(
            "INSERT",
            {},
            RuntimeError("private database detail"),
        )

    monkeypatch.setattr(analysis_routes, "create_queued_run", fail_create)
    response = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "analysis_failed"}
    assert "private database detail" not in response.text
    assert _run_count(postgres_session, repository_id) == 0
    available_slot = capacity.try_acquire()
    assert available_slot is not None
    available_slot.release()
    monkeypatch.setattr(
        analysis_routes, "create_queued_run", original_create_queued_run
    )
    accepted = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )
    assert accepted.status_code == 202
    assert _run_count(postgres_session, repository_id) == 1


def _create_run(
    connection: Connection,
    repository_id: int,
    *,
    status: str,
    created_at: datetime,
    stage: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    warnings: list[dict[str, str]] | None = None,
    started_at: datetime | None = None,
    completed_at: datetime | None = None,
    commit_sha: str | None = None,
) -> int:
    with _session_factory(connection)() as database_session:
        run = AnalysisRun(
            repository_id=repository_id,
            status=status,
            stage=stage,
            error_code=error_code,
            error_message=error_message,
            warnings=[] if warnings is None else warnings,
            created_at=created_at,
            started_at=started_at,
            completed_at=completed_at,
            commit_sha=commit_sha,
        )
        database_session.add(run)
        database_session.flush()
        run_id = run.id
        database_session.commit()
    return run_id


def test_status_without_runs_returns_full_none_shape(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1213)
    _login(client, token)

    response = client.get(f"/repositories/{repository_id}/analysis")

    assert response.status_code == 200
    assert response.json() == {
        "run_id": None,
        "status": "none",
        "stage": None,
        "warnings": [],
        "error_code": None,
        "error_message": None,
        "created_at": None,
        "started_at": None,
        "completed_at": None,
        "commit_sha": None,
    }


def test_status_selects_latest_across_statuses_and_breaks_ties_by_id(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1214)
    _login(client, token)
    earlier = datetime(2026, 12, 1, tzinfo=UTC)
    latest = earlier + timedelta(days=1)
    _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_RUNNING,
        created_at=earlier,
    )
    _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_FAILED,
        created_at=latest,
    )
    expected_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=latest,
        stage="cleanup",
        commit_sha="a" * 40,
    )

    response = client.get(f"/repositories/{repository_id}/analysis")

    assert response.status_code == 200
    assert response.json()["run_id"] == expected_id
    assert response.json()["status"] == RUN_STATUS_COMPLETED


def test_failed_status_includes_stored_errors_warnings_and_only_whitelisted_fields(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client
    repository_id, token = _create_repository(
        postgres_session,
        identity=1215,
        name="C:\\workspace-sentinel-token-sentinel",
    )
    _login(client, token)
    created_at = datetime(2026, 12, 2, tzinfo=UTC)
    started_at = created_at + timedelta(seconds=2)
    completed_at = started_at + timedelta(seconds=5)
    warning = {
        "stage": "discovery",
        "code": "unsupported_files",
        "message": (
            "This repository contains unsupported files. Supported files were analyzed."
        ),
    }
    _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_FAILED,
        created_at=created_at,
        stage="metrics",
        error_code="no_supported_files",
        error_message="Repository analysis failed.",
        warnings=[warning],
        started_at=started_at,
        completed_at=completed_at,
    )

    response = client.get(f"/repositories/{repository_id}/analysis")
    body = response.json()

    assert response.status_code == 200
    assert set(body) == _STATUS_KEYS
    assert body["status"] == RUN_STATUS_FAILED
    assert body["stage"] == "metrics"
    assert body["error_code"] == "no_supported_files"
    assert body["error_message"] == "Repository analysis failed."
    assert body["warnings"] == [warning]
    assert datetime.fromisoformat(body["created_at"]) == created_at
    assert datetime.fromisoformat(body["started_at"]) == started_at
    assert datetime.fromisoformat(body["completed_at"]) == completed_at
    assert "workspace-sentinel" not in response.text
    assert "token-sentinel" not in response.text
    assert "masked_excerpt" not in response.text


def test_completed_status_includes_commit_sha_and_timestamps(
    postgres_session: Connection,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
) -> None:
    client, _, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1216)
    _login(client, token)
    created_at = datetime(2026, 12, 3, tzinfo=UTC)
    started_at = created_at + timedelta(seconds=1)
    completed_at = started_at + timedelta(seconds=3)
    expected_sha = "b" * 40
    _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=created_at,
        stage="cleanup",
        started_at=started_at,
        completed_at=completed_at,
        commit_sha=expected_sha,
    )

    response = client.get(f"/repositories/{repository_id}/analysis")
    body = response.json()

    assert response.status_code == 200
    assert set(body) == _STATUS_KEYS
    assert body["status"] == RUN_STATUS_COMPLETED
    assert body["commit_sha"] == expected_sha
    assert datetime.fromisoformat(body["created_at"]) == created_at
    assert datetime.fromisoformat(body["started_at"]) == started_at
    assert datetime.fromisoformat(body["completed_at"]) == completed_at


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


def _local_git_repository(root: Path) -> tuple[Path, str]:
    source = root / "source-repository"
    source.mkdir()
    subprocess.run(
        ["git", "-C", str(source), "init", "--quiet"],
        check=True,
        capture_output=True,
        shell=False,
    )
    source_file = source / "main.py"
    source_file.write_bytes(b"def add():\n    return 1\n")
    _git(source, "add", "--all")
    environment = os.environ.copy()
    environment.update(_COMMIT_ENV)
    _git(source, "commit", "--quiet", "-m", "fixture", env=environment)
    return source, _git(source, "rev-parse", "HEAD")


def test_analysis_route_e2e_runs_injected_pipeline_and_status_completes(
    postgres_session: Connection,
    monkeypatch: pytest.MonkeyPatch,
    route_client: tuple[
        TestClient, AnalysisCapacity, list[tuple[int, CapacitySlot | None]]
    ],
    tmp_path: Path,
) -> None:
    client, _, _ = route_client
    repository_id, token = _create_repository(postgres_session, identity=1217)
    _login(client, token)
    source, expected_sha = _local_git_repository(tmp_path)

    def precheck(repository, *, max_repo_size_mb: int) -> CloneTarget:
        del max_repo_size_mb
        return CloneTarget(
            repository.github_repo_id,
            repository.owner,
            repository.name,
            1,
        )

    def test_clone(target, run_dir, **kwargs) -> str:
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

    dependencies = AnalysisDependencies(
        session_factory=_session_factory(postgres_session),
        options=PipelineOptions(tmp_path / "workspaces"),
        precheck=precheck,
        clone=test_clone,
        workspace_create=create_run_dir,
        workspace_cleanup=cleanup_run_dir,
        read_source_file=read_source_file,
    )

    def e2e_runner(run_id: int, slot: CapacitySlot | None) -> None:
        execute_analysis_run(run_id, slot, dependencies=dependencies)

    from app.main import app

    monkeypatch.setitem(
        app.dependency_overrides,
        analysis_routes.get_analysis_runner,
        lambda: e2e_runner,
    )

    start = client.post(
        f"/repositories/{repository_id}/analyze",
        headers={"Origin": "http://localhost:3000"},
    )
    assert start.status_code == 202
    run_id = start.json()["run_id"]

    status = client.get(f"/repositories/{repository_id}/analysis")

    assert status.status_code == 200
    assert status.json()["run_id"] == run_id
    assert status.json()["status"] == RUN_STATUS_COMPLETED
    assert status.json()["stage"] == "cleanup"
    assert status.json()["commit_sha"] == expected_sha
