"""PostgreSQL-backed tests for file and finding result routes."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

from app.auth.session import SESSION_COOKIE_NAME, create_session
from app.database.models import AnalysisRun, File, Finding, Repository, User
from app.database.run_states import (
    RUN_STATUS_COMPLETED,
    RUN_STATUS_FAILED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
)
from app.repositories.authorization import (
    FILE_NOT_FOUND,
    FINDING_NOT_FOUND,
    get_owned_file,
    get_owned_finding,
)

_FILE_KEYS = {
    "id",
    "path",
    "language",
    "file_kind",
    "loc",
    "functions",
    "classes",
    "imports",
    "complexity",
    "coverage",
}
_FINDING_KEYS = {
    "id",
    "type",
    "severity",
    "line",
    "message",
    "measured_value",
    "threshold",
}
_PAGE_KEYS = {"items", "total", "limit", "offset"}
_NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _session_factory(connection: Connection) -> sessionmaker[Session]:
    return sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
    )


def _create_repository(
    connection: Connection,
    *,
    identity: int,
) -> tuple[int, str]:
    with _session_factory(connection)() as database_session:
        user = User(
            github_user_id=identity,
            username=f"results-user-{identity}",
            email=None,
        )
        database_session.add(user)
        database_session.flush()
        repository = Repository(
            user_id=user.id,
            github_repo_id=identity + 20_000,
            name=f"results-repo-{identity}",
            owner=f"results-user-{identity}",
            default_branch="main",
            is_archived=False,
            is_available=True,
        )
        database_session.add(repository)
        database_session.flush()
        repository_id = repository.id
        token = create_session(database_session, user.id).value
        database_session.commit()
    return repository_id, token


def _create_run(
    connection: Connection,
    repository_id: int,
    *,
    status: str,
    created_at: datetime,
) -> int:
    with _session_factory(connection)() as database_session:
        run = AnalysisRun(
            repository_id=repository_id,
            status=status,
            created_at=created_at,
        )
        database_session.add(run)
        database_session.flush()
        run_id = run.id
        database_session.commit()
    return run_id


def _create_file(
    connection: Connection,
    analysis_id: int,
    path: str,
    *,
    file_kind: str = "source",
    loc: int = 12,
    functions: int = 2,
    classes: int = 1,
    imports: int = 3,
    complexity: int | None = 5,
    coverage: float | None = None,
) -> int:
    with _session_factory(connection)() as database_session:
        file = File(
            analysis_id=analysis_id,
            path=path,
            language="python",
            file_kind=file_kind,
            loc=loc,
            functions=functions,
            classes=classes,
            imports=imports,
            complexity=complexity,
            coverage=coverage,
        )
        database_session.add(file)
        database_session.flush()
        file_id = file.id
        database_session.commit()
    return file_id


def _create_finding(
    connection: Connection,
    file_id: int,
    *,
    finding_type: str,
    severity: str = "LOW",
    line: int | None,
    message: str,
    measured_value: int | None = 4,
    threshold: int | None = 3,
    masked_excerpt: str | None = None,
    finding_id: int | None = None,
) -> int:
    with _session_factory(connection)() as database_session:
        finding = Finding(
            file_id=file_id,
            type=finding_type,
            severity=severity,
            line=line,
            message=message,
            measured_value=measured_value,
            threshold=threshold,
            masked_excerpt=masked_excerpt,
        )
        if finding_id is not None:
            finding.id = finding_id
        database_session.add(finding)
        database_session.flush()
        created_id = finding.id
        database_session.commit()
    return created_id


def _login(client: TestClient, token: str) -> None:
    client.cookies.set(SESSION_COOKIE_NAME, token)


@pytest.fixture
def results_client(
    postgres_session: Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    from app.database.session import get_db
    from app.main import app

    def override_get_db() -> Generator[Session, None, None]:
        database_session = _session_factory(postgres_session)()
        try:
            yield database_session
        finally:
            # Commit releases this savepoint so nested-session writes survive.
            try:
                database_session.commit()
            finally:
                database_session.close()

    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_results_routes_require_authentication(
    results_client: TestClient,
) -> None:
    files_response = results_client.get("/repositories/1/files")
    findings_response = results_client.get("/files/1/findings")

    assert files_response.status_code == 401
    assert files_response.json() == {"detail": "Authentication required."}
    assert findings_response.status_code == 401
    assert findings_response.json() == {"detail": "Authentication required."}


def test_files_route_hides_non_owned_and_missing_repositories(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    _, owner_token = _create_repository(postgres_session, identity=2101)
    other_repository_id, _ = _create_repository(postgres_session, identity=2102)
    _login(results_client, owner_token)

    other_response = results_client.get(f"/repositories/{other_repository_id}/files")
    missing_response = results_client.get("/repositories/999999/files")

    assert other_response.status_code == missing_response.status_code == 404
    assert other_response.json() == missing_response.json()


def test_findings_route_hides_non_owned_and_missing_files(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    _, owner_token = _create_repository(
        postgres_session,
        identity=2103,
    )
    other_repository_id, _ = _create_repository(postgres_session, identity=2104)
    run_id = _create_run(
        postgres_session,
        other_repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    other_file_id = _create_file(postgres_session, run_id, "src/private.py")
    _login(results_client, owner_token)

    other_response = results_client.get(f"/files/{other_file_id}/findings")
    missing_response = results_client.get("/files/999999/findings")

    assert other_response.status_code == missing_response.status_code == 404
    assert other_response.json() == missing_response.json()
    assert other_response.json() == {"detail": FILE_NOT_FOUND}


def test_files_returns_empty_page_when_no_completed_run_exists(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2105)
    running_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_RUNNING,
        created_at=_NOW,
    )
    _create_file(postgres_session, running_id, "src/running.py")
    _login(results_client, token)

    response = results_client.get(f"/repositories/{repository_id}/files")

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 50, "offset": 0}


def test_files_use_only_the_latest_completed_run(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2106)
    older_run = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    latest_run = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW + timedelta(days=1),
    )
    running_run = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_RUNNING,
        created_at=_NOW + timedelta(days=2),
    )
    _create_file(postgres_session, older_run, "old/older.py")
    latest_file_id = _create_file(postgres_session, latest_run, "new/latest.py")
    _create_file(postgres_session, running_run, "running/not-visible.py")
    _login(results_client, token)

    response = results_client.get(f"/repositories/{repository_id}/files")
    body = response.json()

    assert response.status_code == 200
    assert body["total"] == 1
    assert body["items"] == [
        {
            "id": latest_file_id,
            "path": "new/latest.py",
            "language": "python",
            "file_kind": "source",
            "loc": 12,
            "functions": 2,
            "classes": 1,
            "imports": 3,
            "complexity": 5,
            "coverage": None,
        }
    ]
    assert set(body["items"][0]) == _FILE_KEYS
    assert "not-visible.py" not in response.text


def test_files_filter_test_kind_and_order_paths_with_c_collation(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2107)
    run_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    paths = ["src/a_file.py", "src/a/sub.py", "src/A.py", "src/a.py"]
    for path in paths:
        _create_file(postgres_session, run_id, path)
    _create_file(
        postgres_session,
        run_id,
        "tests/test_sample.py",
        file_kind="test",
    )
    _login(results_client, token)

    default_response = results_client.get(f"/repositories/{repository_id}/files")
    all_response = results_client.get(
        f"/repositories/{repository_id}/files",
        params={"include_tests": "true"},
    )
    paged_response = results_client.get(
        f"/repositories/{repository_id}/files",
        params={"limit": 2, "offset": 1},
    )
    beyond_response = results_client.get(
        f"/repositories/{repository_id}/files",
        params={"limit": 2, "offset": 20},
    )

    expected_source_paths = [
        "src/A.py",
        "src/a.py",
        "src/a/sub.py",
        "src/a_file.py",
    ]
    assert expected_source_paths == sorted(paths)
    default_body = default_response.json()
    all_body = all_response.json()
    assert default_response.status_code == all_response.status_code == 200
    assert default_body["total"] == 4
    assert [item["path"] for item in default_body["items"]] == expected_source_paths
    assert all(set(item) == _FILE_KEYS for item in default_body["items"])
    assert all_body["total"] == 5
    assert [item["file_kind"] for item in all_body["items"]].count("test") == 1
    assert [item["path"] for item in all_body["items"]][-1] == "tests/test_sample.py"
    assert set(default_body) == set(all_body) == _PAGE_KEYS
    assert paged_response.json() == {
        "items": default_body["items"][1:3],
        "total": 4,
        "limit": 2,
        "offset": 1,
    }
    assert beyond_response.json() == {
        "items": [],
        "total": 4,
        "limit": 2,
        "offset": 20,
    }


@pytest.mark.parametrize(
    ("route", "query"),
    [
        ("files", {"limit": "0"}),
        ("files", {"limit": "101"}),
        ("files", {"limit": "-1"}),
        ("files", {"limit": "invalid"}),
        ("files", {"offset": "-1"}),
        ("files", {"offset": "invalid"}),
        ("findings", {"limit": "0"}),
        ("findings", {"limit": "101"}),
        ("findings", {"limit": "-1"}),
        ("findings", {"limit": "invalid"}),
        ("findings", {"offset": "-1"}),
        ("findings", {"offset": "invalid"}),
    ],
)
def test_results_routes_reject_invalid_pagination(
    route: str,
    query: dict[str, str],
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(
        postgres_session,
        identity=2108,
    )
    run_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    file_id = _create_file(postgres_session, run_id, "src/example.py")
    _login(results_client, token)
    path = (
        f"/repositories/{repository_id}/files"
        if route == "files"
        else f"/files/{file_id}/findings"
    )

    response = results_client.get(path, params=query)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "status",
    [RUN_STATUS_QUEUED, RUN_STATUS_RUNNING, RUN_STATUS_FAILED],
)
def test_findings_are_hidden_for_non_completed_runs(
    status: str,
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(
        postgres_session,
        identity=2109,
    )
    run_id = _create_run(
        postgres_session,
        repository_id,
        status=status,
        created_at=_NOW,
    )
    file_id = _create_file(postgres_session, run_id, "src/not-ready.py")
    _login(results_client, token)

    response = results_client.get(f"/files/{file_id}/findings")
    missing_response = results_client.get("/files/999999/findings")

    assert response.status_code == missing_response.status_code == 404
    assert response.json() == missing_response.json() == {"detail": FILE_NOT_FOUND}


def test_findings_from_older_completed_run_are_visible(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2110)
    older_run = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    latest_run = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW + timedelta(days=1),
    )
    older_file_id = _create_file(postgres_session, older_run, "old/file.py")
    _create_file(postgres_session, latest_run, "new/file.py")
    _create_finding(
        postgres_session,
        older_file_id,
        finding_type="old_finding",
        line=3,
        message="Older completed run finding",
    )
    _login(results_client, token)

    response = results_client.get(f"/files/{older_file_id}/findings")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["message"] == "Older completed run finding"


def test_findings_are_ordered_and_never_expose_masked_excerpt(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2111)
    run_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    file_id = _create_file(postgres_session, run_id, "src/findings.py")
    with _session_factory(postgres_session)() as database_session:
        max_id = database_session.scalar(select(func.max(Finding.id))) or 0
    first_id = max_id + 101
    late_alpha_id = _create_finding(
        postgres_session,
        file_id,
        finding_type="alpha",
        line=8,
        message="Alpha with later ID",
        finding_id=first_id + 1,
    )
    early_alpha_id = _create_finding(
        postgres_session,
        file_id,
        finding_type="alpha",
        line=8,
        message="Alpha with earlier ID",
        finding_id=first_id,
    )
    zeta_id = _create_finding(
        postgres_session,
        file_id,
        finding_type="zeta",
        line=8,
        message="Zeta on line eight",
        finding_id=first_id + 2,
    )
    null_line_id = _create_finding(
        postgres_session,
        file_id,
        finding_type="null_line",
        line=None,
        message="No source line",
        masked_excerpt="MASKED-EXCERPT-SENTINEL-NEVER-RETURN",
        finding_id=first_id + 3,
    )
    _login(results_client, token)

    response = results_client.get(f"/files/{file_id}/findings")
    body = response.json()

    assert response.status_code == 200
    assert set(body) == _PAGE_KEYS
    assert body["total"] == 4
    assert body["limit"] == 50
    assert body["offset"] == 0
    assert [item["id"] for item in body["items"]] == [
        null_line_id,
        early_alpha_id,
        late_alpha_id,
        zeta_id,
    ]
    assert [item["type"] for item in body["items"]] == [
        "null_line",
        "alpha",
        "alpha",
        "zeta",
    ]
    assert body["items"][0] == {
        "id": null_line_id,
        "type": "null_line",
        "severity": "LOW",
        "line": None,
        "message": "No source line",
        "measured_value": 4,
        "threshold": 3,
    }
    assert all(set(item) == _FINDING_KEYS for item in body["items"])
    assert all(
        "file_id" not in item and "masked_excerpt" not in item for item in body["items"]
    )
    assert "MASKED-EXCERPT-SENTINEL-NEVER-RETURN" not in response.text


def test_findings_pagination_and_offset_beyond_total(
    postgres_session: Connection,
    results_client: TestClient,
) -> None:
    repository_id, token = _create_repository(postgres_session, identity=2112)
    run_id = _create_run(
        postgres_session,
        repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    file_id = _create_file(postgres_session, run_id, "src/page.py")
    for line in (10, 20, 30):
        _create_finding(
            postgres_session,
            file_id,
            finding_type="line_finding",
            line=line,
            message=f"Line {line}",
        )
    _login(results_client, token)

    paged_response = results_client.get(
        f"/files/{file_id}/findings",
        params={"limit": 2, "offset": 1},
    )
    beyond_response = results_client.get(
        f"/files/{file_id}/findings",
        params={"limit": 2, "offset": 10},
    )

    assert paged_response.status_code == beyond_response.status_code == 200
    assert [item["line"] for item in paged_response.json()["items"]] == [20, 30]
    assert paged_response.json()["total"] == 3
    assert paged_response.json()["limit"] == 2
    assert paged_response.json()["offset"] == 1
    assert beyond_response.json() == {
        "items": [],
        "total": 3,
        "limit": 2,
        "offset": 10,
    }


def test_get_owned_file_contract_uses_owner_chain_without_status_filter(
    postgres_session: Connection,
) -> None:
    owner_repository_id, _ = _create_repository(postgres_session, identity=2113)
    other_repository_id, _ = _create_repository(postgres_session, identity=2114)
    owner_run_id = _create_run(
        postgres_session,
        owner_repository_id,
        status=RUN_STATUS_RUNNING,
        created_at=_NOW,
    )
    other_run_id = _create_run(
        postgres_session,
        other_repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    owned_file_id = _create_file(postgres_session, owner_run_id, "src/owned.py")
    other_file_id = _create_file(postgres_session, other_run_id, "src/other.py")
    with _session_factory(postgres_session)() as database_session:
        owner = database_session.scalar(select(User).where(User.github_user_id == 2113))
        assert owner is not None
        owned_file = get_owned_file(owned_file_id, owner, database_session)
        assert owned_file.id == owned_file_id

        with pytest.raises(HTTPException) as other_error:
            get_owned_file(other_file_id, owner, database_session)
        with pytest.raises(HTTPException) as missing_error:
            get_owned_file(999999, owner, database_session)

    assert other_error.value.status_code == missing_error.value.status_code == 404
    assert other_error.value.detail == missing_error.value.detail == FILE_NOT_FOUND


def test_get_owned_finding_contract_uses_owner_chain_without_status_filter(
    postgres_session: Connection,
) -> None:
    owner_repository_id, _ = _create_repository(postgres_session, identity=2115)
    other_repository_id, _ = _create_repository(postgres_session, identity=2116)
    owner_run_id = _create_run(
        postgres_session,
        owner_repository_id,
        status=RUN_STATUS_RUNNING,
        created_at=_NOW,
    )
    other_run_id = _create_run(
        postgres_session,
        other_repository_id,
        status=RUN_STATUS_COMPLETED,
        created_at=_NOW,
    )
    owned_file_id = _create_file(postgres_session, owner_run_id, "src/owned.py")
    other_file_id = _create_file(postgres_session, other_run_id, "src/other.py")
    owned_finding_id = _create_finding(
        postgres_session,
        owned_file_id,
        finding_type="owned",
        line=1,
        message="Owned finding",
    )
    other_finding_id = _create_finding(
        postgres_session,
        other_file_id,
        finding_type="other",
        line=1,
        message="Other finding",
    )
    with _session_factory(postgres_session)() as database_session:
        owner = database_session.scalar(select(User).where(User.github_user_id == 2115))
        assert owner is not None
        owned_finding = get_owned_finding(
            owned_finding_id,
            owner,
            database_session,
        )
        assert owned_finding.id == owned_finding_id

        with pytest.raises(HTTPException) as other_error:
            get_owned_finding(other_finding_id, owner, database_session)
        with pytest.raises(HTTPException) as missing_error:
            get_owned_finding(999999, owner, database_session)

    assert other_error.value.status_code == missing_error.value.status_code == 404
    assert other_error.value.detail == missing_error.value.detail == FINDING_NOT_FOUND
