"""Repository ownership authorization dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DatabaseSession

from app.auth.session import get_current_user
from app.database.models import AnalysisRun, File, Finding, Repository, User
from app.database.session import get_db

REPOSITORY_NOT_FOUND = "Repository not found."
FILE_NOT_FOUND = "File not found."
FINDING_NOT_FOUND = "Finding not found."


def get_owned_repository(
    repo_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database_session: Annotated[DatabaseSession, Depends(get_db)],
) -> Repository:
    """Return a repository owned by the authenticated user or raise 404."""
    repository = database_session.get(Repository, repo_id)
    if repository is None or repository.user_id != current_user.id:
        raise HTTPException(status_code=404, detail=REPOSITORY_NOT_FOUND)
    return repository


def get_owned_file(
    file_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database_session: Annotated[DatabaseSession, Depends(get_db)],
) -> File:
    """Return a file owned by the authenticated user or raise 404."""
    file = database_session.scalar(
        select(File)
        .join(File.analysis)
        .join(AnalysisRun.repository)
        .where(
            File.id == file_id,
            Repository.user_id == current_user.id,
        )
    )
    if file is None:
        raise HTTPException(status_code=404, detail=FILE_NOT_FOUND)
    return file


def get_owned_finding(
    finding_id: int,
    current_user: Annotated[User, Depends(get_current_user)],
    database_session: Annotated[DatabaseSession, Depends(get_db)],
) -> Finding:
    """Return a finding owned by the authenticated user or raise 404."""
    finding = database_session.scalar(
        select(Finding)
        .join(Finding.file)
        .join(File.analysis)
        .join(AnalysisRun.repository)
        .where(
            Finding.id == finding_id,
            Repository.user_id == current_user.id,
        )
    )
    if finding is None:
        raise HTTPException(status_code=404, detail=FINDING_NOT_FOUND)
    return finding
