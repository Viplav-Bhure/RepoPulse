"""Batch persistence integration tests using the shared PostgreSQL fixture."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.discovery import DiscoveredFile, FileKind, Language
from app.analyzer.metrics import FileMetrics, LineTypeCounts, MetricsResult
from app.analyzer.pipeline import PipelineFileResult, PipelineResult
from app.analyzer.static_rules import StaticFinding
from app.database.models import AnalysisRun, File, Finding, Repository, User
from app.database.run_persistence import (
    DatabaseResultSink,
    StaleAnalysisRunError,
)
from app.security.types import SecurityFinding


def _session_factory(connection: Connection) -> sessionmaker[Session]:
    return sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
    )


def _create_run(
    connection: Connection,
    identity: int,
    *,
    status: str = "running",
) -> tuple[int, int]:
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
        run = AnalysisRun(repository=repository, status=status)
        database_session.add(run)
        database_session.flush()
        repository_id, run_id = repository.id, run.id
        database_session.commit()
    return repository_id, run_id


def _file_result(
    path: str,
    language: Language,
    kind: FileKind,
    *,
    complexity: int | None,
    static_findings: tuple[StaticFinding, ...] = (),
    security_findings: tuple[SecurityFinding, ...] = (),
) -> PipelineFileResult:
    metrics = MetricsResult(
        parse_error_count=0,
        usable=True,
        file_metrics=FileMetrics(
            loc=12,
            line_types=LineTypeCounts(10, 1, 1, 0),
            functions=1 if complexity is not None else 0,
            classes=1,
            imports=2,
            complexity=complexity,
        ),
        definitions=(),
        units=(),
    )
    return PipelineFileResult(
        file=DiscoveredFile(path, language, kind, 100),
        metrics=metrics,
        static_findings=static_findings,
        security_findings=security_findings,
    )


def _pipeline_result(
    files: tuple[PipelineFileResult, ...],
) -> PipelineResult:
    return PipelineResult(
        success=True,
        commit_sha="a" * 40,
        files=files,
        warnings=(),
        stage="persisting",
    )


def test_result_sink_persists_fixture_languages_and_joins_findings_by_path(
    postgres_session: Connection,
) -> None:
    _, run_id = _create_run(postgres_session, 801)
    py_path = "py_basic/source.py"
    js_path = "js_basic/source.js"
    tsx_path = "mixed_langs/widget.tsx"
    files = (
        _file_result(
            tsx_path,
            "typescript",
            "source",
            complexity=3,
            security_findings=(
                SecurityFinding(
                    type="hardcoded_secret",
                    severity="HIGH",
                    path=tsx_path,
                    line=9,
                    message="Hardcoded Secret - CLIENT_KEY",
                    masked_excerpt='CLIENT_KEY = "[REDACTED]"',
                ),
            ),
        ),
        _file_result(
            js_path,
            "javascript",
            "test",
            complexity=None,
            static_findings=(
                StaticFinding(
                    type="large_file",
                    severity="LOW",
                    path=js_path,
                    line=None,
                    message="File size threshold exceeded.",
                    measured_value=501,
                    threshold=500,
                ),
            ),
        ),
        _file_result(
            py_path,
            "python",
            "source",
            complexity=2,
            static_findings=(
                StaticFinding(
                    type="high_complexity",
                    severity="LOW",
                    path=py_path,
                    line=3,
                    message="Complexity threshold exceeded.",
                    measured_value=12,
                    threshold=10,
                ),
            ),
        ),
    )

    DatabaseResultSink(_session_factory(postgres_session), run_id).persist(
        _pipeline_result(files)
    )

    persisted_files = postgres_session.execute(
        select(
            File.path,
            File.language,
            File.file_kind,
            File.loc,
            File.functions,
            File.classes,
            File.imports,
            File.complexity,
            File.coverage,
        )
        .where(File.analysis_id == run_id)
        .order_by(File.path)
    ).all()
    assert [row.path for row in persisted_files] == [js_path, tsx_path, py_path]
    assert persisted_files[0].language == "javascript"
    assert persisted_files[0].file_kind == "test"
    assert persisted_files[0].complexity is None
    assert persisted_files[0].coverage is None
    assert persisted_files[1].language == "typescript"
    assert persisted_files[1].complexity == 3
    assert persisted_files[2].complexity == 2

    findings = postgres_session.execute(
        select(
            File.path,
            Finding.type,
            Finding.line,
            Finding.measured_value,
            Finding.threshold,
            Finding.masked_excerpt,
        )
        .join(File, Finding.file_id == File.id)
        .where(File.analysis_id == run_id)
        .order_by(File.path, Finding.line)
    ).all()
    assert [(row.path, row.type) for row in findings] == [
        (js_path, "large_file"),
        (tsx_path, "hardcoded_secret"),
        (py_path, "high_complexity"),
    ]
    assert findings[0].measured_value == 501
    assert findings[0].threshold == 500
    assert findings[0].masked_excerpt is None
    assert findings[1].measured_value is None
    assert findings[1].threshold is None
    assert findings[1].masked_excerpt == 'CLIENT_KEY = "[REDACTED]"'
    assert findings[2].measured_value == 12
    assert findings[2].threshold == 10


def test_result_sink_chunks_many_findings_with_a_small_bind_budget(
    postgres_session: Connection,
) -> None:
    _, run_id = _create_run(postgres_session, 802)
    path = "py_basic/source.py"
    static_findings = tuple(
        StaticFinding(
            type="high_complexity",
            severity="LOW",
            path=path,
            line=line,
            message=f"Finding {line}.",
            measured_value=11 + line,
            threshold=10,
        )
        for line in range(1, 22)
    )
    security_findings = tuple(
        SecurityFinding(
            type="unsafe_function_usage",
            severity="MEDIUM",
            path=path,
            line=line,
            message="Unsafe Function Usage - eval",
            masked_excerpt=None,
        )
        for line in range(22, 26)
    )
    result = _pipeline_result(
        (
            _file_result(
                path,
                "python",
                "source",
                complexity=4,
                static_findings=static_findings,
                security_findings=security_findings,
            ),
        )
    )

    DatabaseResultSink(
        _session_factory(postgres_session),
        run_id,
        max_bind_parameters=16,
    ).persist(result)

    assert (
        postgres_session.scalar(
            select(func.count())
            .select_from(Finding)
            .join(File)
            .where(File.analysis_id == run_id)
        )
        == 25
    )


def test_result_sink_rolls_back_all_rows_on_batch_failure(
    postgres_session: Connection,
) -> None:
    _, run_id = _create_run(postgres_session, 803)
    path = "source.py"
    invalid_finding = StaticFinding(
        type="high_complexity",
        severity="CRITICAL",  # type: ignore[arg-type]
        path=path,
        line=3,
        message="Invalid severity should fail the database check.",
        measured_value=20,
        threshold=10,
    )
    files = (
        _file_result(
            path, "python", "source", complexity=1, static_findings=(invalid_finding,)
        ),
    )

    with pytest.raises(IntegrityError):
        DatabaseResultSink(_session_factory(postgres_session), run_id).persist(
            _pipeline_result(files)
        )

    assert (
        postgres_session.scalar(
            select(func.count()).select_from(File).where(File.analysis_id == run_id)
        )
        == 0
    )
    assert (
        postgres_session.scalar(
            select(func.count())
            .select_from(Finding)
            .join(File)
            .where(File.analysis_id == run_id)
        )
        == 0
    )


def test_result_sink_rejects_non_running_run_without_writing(
    postgres_session: Connection,
) -> None:
    _, run_id = _create_run(postgres_session, 804, status="queued")
    result = _pipeline_result(
        (_file_result("source.py", "python", "source", complexity=1),)
    )

    with pytest.raises(StaleAnalysisRunError):
        DatabaseResultSink(_session_factory(postgres_session), run_id).persist(result)

    assert (
        postgres_session.scalar(
            select(func.count()).select_from(File).where(File.analysis_id == run_id)
        )
        == 0
    )
