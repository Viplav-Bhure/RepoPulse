"""Batch persistence for one analysis pipeline result."""

from collections.abc import Iterable, Iterator

from sqlalchemy import insert, select
from sqlalchemy.orm import Session, sessionmaker

from app.analyzer.pipeline import PipelineFileResult, PipelineResult
from app.database.models import AnalysisRun, File, Finding
from app.database.run_states import RUN_STATUS_RUNNING

MAX_BIND_PARAMETERS = 30_000
FILE_ROW_PARAMETER_COUNT = 10
FINDING_ROW_PARAMETER_COUNT = 8


class StaleAnalysisRunError(RuntimeError):
    """The analysis run is missing or is no longer running."""


class DatabaseResultSink:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        run_id: int,
        *,
        max_bind_parameters: int = MAX_BIND_PARAMETERS,
    ) -> None:
        if (
            isinstance(max_bind_parameters, bool)
            or not isinstance(max_bind_parameters, int)
            or not FILE_ROW_PARAMETER_COUNT
            <= max_bind_parameters
            <= MAX_BIND_PARAMETERS
        ):
            raise ValueError(
                f"max_bind_parameters must be between "
                f"{FILE_ROW_PARAMETER_COUNT} and {MAX_BIND_PARAMETERS}."
            )
        self._session_factory = session_factory
        self._run_id = run_id
        self._max_bind_parameters = max_bind_parameters

    def persist(self, result: PipelineResult) -> None:
        with self._session_factory.begin() as database_session:
            status = database_session.execute(
                select(AnalysisRun.status)
                .where(AnalysisRun.id == self._run_id)
                .with_for_update()
            ).scalar_one_or_none()
            if status != RUN_STATUS_RUNNING:
                raise StaleAnalysisRunError(
                    "Analysis results can only be persisted for a running run."
                )

            file_ids: dict[str, int] = {}
            for chunk in _chunks(
                _file_values(self._run_id, result.files),
                self._max_bind_parameters // FILE_ROW_PARAMETER_COUNT,
            ):
                inserted = database_session.execute(
                    insert(File).values(chunk).returning(File.id, File.path)
                )
                for file_id, path in inserted:
                    file_ids[path] = file_id

            if len(file_ids) != len(result.files):
                raise RuntimeError("File insert did not return every persisted path.")

            for chunk in _chunks(
                _finding_values(result.files, file_ids),
                self._max_bind_parameters // FINDING_ROW_PARAMETER_COUNT,
            ):
                database_session.execute(insert(Finding).values(chunk))


def _file_values(
    run_id: int,
    files: tuple[PipelineFileResult, ...],
) -> Iterator[dict[str, object]]:
    for file_result in sorted(files, key=lambda item: item.file.path):
        metrics = file_result.metrics.file_metrics
        if not file_result.metrics.usable or metrics is None:
            raise ValueError("Pipeline result contains unusable file metrics.")
        yield {
            "analysis_id": run_id,
            "path": file_result.file.path,
            "language": file_result.file.language,
            "file_kind": file_result.file.kind,
            "loc": metrics.loc,
            "functions": metrics.functions,
            "classes": metrics.classes,
            "imports": metrics.imports,
            "complexity": metrics.complexity,
            "coverage": None,
        }


def _finding_values(
    files: tuple[PipelineFileResult, ...],
    file_ids: dict[str, int],
) -> Iterator[dict[str, object]]:
    for file_result in sorted(files, key=lambda item: item.file.path):
        path = file_result.file.path
        file_id = file_ids.get(path)
        if file_id is None:
            raise ValueError("Finding file is missing from the persistence batch.")

        for finding in file_result.static_findings:
            if finding.path != path:
                raise ValueError("Static finding path does not match its file.")
            yield {
                "file_id": file_id,
                "type": finding.type,
                "severity": finding.severity,
                "line": finding.line,
                "message": finding.message,
                "measured_value": finding.measured_value,
                "threshold": finding.threshold,
                "masked_excerpt": None,
            }
        for finding in file_result.security_findings:
            if finding.path != path:
                raise ValueError("Security finding path does not match its file.")
            yield {
                "file_id": file_id,
                "type": finding.type,
                "severity": finding.severity,
                "line": finding.line,
                "message": finding.message,
                "measured_value": None,
                "threshold": None,
                "masked_excerpt": finding.masked_excerpt,
            }


def serialize_pipeline_warnings(result: PipelineResult) -> list[dict[str, str]]:
    return [
        {
            "stage": warning.stage,
            "code": warning.code,
            "message": warning.message,
        }
        for warning in result.warnings
    ]


def _chunks(
    rows: Iterable[dict[str, object]], max_rows: int
) -> Iterator[list[dict[str, object]]]:
    chunk: list[dict[str, object]] = []
    for row in rows:
        chunk.append(row)
        if len(chunk) == max_rows:
            yield chunk
            chunk = []
    if chunk:
        yield chunk
