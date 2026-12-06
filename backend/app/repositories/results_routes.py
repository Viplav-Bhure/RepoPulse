"""Analysis file and finding result routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import AnalysisRun, File, Finding, Repository
from app.database.run_states import RUN_STATUS_COMPLETED
from app.database.session import get_db
from app.repositories.analysis_schemas import (
    FileResultResponse,
    FileResultsPageResponse,
    FindingResultResponse,
    FindingResultsPageResponse,
)
from app.repositories.authorization import (
    FILE_NOT_FOUND,
    get_owned_file,
    get_owned_repository,
)

router = APIRouter(tags=["analysis"])


@router.get(
    "/repositories/{repo_id}/files",
    response_model=FileResultsPageResponse,
)
def get_repository_files_route(
    repository: Annotated[Repository, Depends(get_owned_repository)],
    database_session: Annotated[Session, Depends(get_db)],
    include_tests: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> FileResultsPageResponse:
    """Return a page of files from the latest completed run."""
    completed_run_id = database_session.scalar(
        select(AnalysisRun.id)
        .where(
            AnalysisRun.repository_id == repository.id,
            AnalysisRun.status == RUN_STATUS_COMPLETED,
        )
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    if completed_run_id is None:
        return FileResultsPageResponse(
            items=[],
            total=0,
            limit=limit,
            offset=offset,
        )

    filters = [File.analysis_id == completed_run_id]
    if not include_tests:
        filters.append(File.file_kind == "source")

    total = database_session.scalar(
        select(func.count()).select_from(File).where(*filters)
    )
    files = database_session.scalars(
        select(File)
        .where(*filters)
        .order_by(File.path.collate("C").asc())
        .offset(offset)
        .limit(limit)
    ).all()
    return FileResultsPageResponse(
        items=[FileResultResponse.model_validate(file) for file in files],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/files/{file_id}/findings",
    response_model=FindingResultsPageResponse,
)
def get_file_findings_route(
    file: Annotated[File, Depends(get_owned_file)],
    database_session: Annotated[Session, Depends(get_db)],
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> FindingResultsPageResponse:
    """Return findings only when the file's run is completed."""
    run_status = database_session.scalar(
        select(AnalysisRun.status).where(AnalysisRun.id == file.analysis_id)
    )
    if run_status != RUN_STATUS_COMPLETED:
        raise HTTPException(status_code=404, detail=FILE_NOT_FOUND)

    filters = [Finding.file_id == file.id]
    total = database_session.scalar(
        select(func.count()).select_from(Finding).where(*filters)
    )
    findings = database_session.scalars(
        select(Finding)
        .where(*filters)
        .order_by(
            Finding.line.asc().nulls_first(),
            Finding.type.asc(),
            Finding.id.asc(),
        )
        .offset(offset)
        .limit(limit)
    ).all()
    return FindingResultsPageResponse(
        items=[FindingResultResponse.model_validate(finding) for finding in findings],
        total=total or 0,
        limit=limit,
        offset=offset,
    )
