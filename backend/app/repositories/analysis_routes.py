"""Repository analysis start and status routes."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.csrf import require_trusted_origin
from app.database.models import AnalysisRun, Repository
from app.database.session import get_db
from app.repositories.analysis_schemas import (
    AnalysisStartResponse,
    AnalysisStatusResponse,
)
from app.repositories.authorization import get_owned_repository
from app.repositories.service import compute_repository_status
from app.services.analysis import (
    ActiveRunError,
    AnalysisCapacity,
    CapacitySlot,
    create_queued_run,
    fail_queued_run,
    get_analysis_capacity,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/repositories", tags=["analysis"])

AnalysisRunner = Callable[[int, CapacitySlot | None], None]


def get_analysis_session_factory() -> sessionmaker[Session]:
    """Resolve the production factory lazily so tests can inject their own."""
    from app.database.session import SessionLocal

    return SessionLocal


def get_analysis_runner() -> AnalysisRunner:
    """Resolve the production runner lazily; route tests can override it."""
    from app.services.analysis import execute_analysis_run

    return execute_analysis_run


def _status_response(run: AnalysisRun | None) -> AnalysisStatusResponse:
    if run is None:
        return AnalysisStatusResponse(
            run_id=None,
            status="none",
            stage=None,
            warnings=[],
            error_code=None,
            error_message=None,
            created_at=None,
            started_at=None,
            completed_at=None,
            commit_sha=None,
        )

    return AnalysisStatusResponse(
        run_id=run.id,
        status=run.status,
        stage=run.stage,
        warnings=run.warnings,
        error_code=run.error_code,
        error_message=run.error_message,
        created_at=run.created_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        commit_sha=run.commit_sha,
    )


@router.post(
    "/{repo_id}/analyze",
    status_code=202,
    response_model=AnalysisStartResponse,
)
def start_analysis_route(
    background_tasks: BackgroundTasks,
    repository: Annotated[Repository, Depends(get_owned_repository)],
    _origin_check: Annotated[None, Depends(require_trusted_origin)],
    capacity: Annotated[AnalysisCapacity, Depends(get_analysis_capacity)],
    session_factory: Annotated[
        sessionmaker[Session], Depends(get_analysis_session_factory)
    ],
    runner: Annotated[AnalysisRunner, Depends(get_analysis_runner)],
) -> AnalysisStartResponse:
    """Queue an analysis for an owned, available, non-archived repository."""
    _, _, _, _, can_analyze = compute_repository_status(
        is_archived=repository.is_archived,
        default_branch=repository.default_branch,
    )
    if not repository.is_available or not can_analyze:
        raise HTTPException(status_code=409, detail="repository_not_analyzable")

    slot = capacity.try_acquire()
    if slot is None:
        raise HTTPException(status_code=429, detail="analysis_capacity")

    try:
        run_id = create_queued_run(session_factory, repository.id)
    except ActiveRunError:
        slot.release()
        raise HTTPException(status_code=409, detail="analysis_in_progress") from None
    except Exception as error:
        slot.release()
        logger.error(
            "analysis_run_create_failed",
            extra={
                "repository_id": repository.id,
                "exception_type": type(error).__name__,
            },
        )
        raise HTTPException(status_code=500, detail="analysis_failed") from None

    try:
        response = AnalysisStartResponse(run_id=run_id, status="queued")
    except Exception:
        try:
            fail_queued_run(session_factory, run_id)
        finally:
            slot.release()
        raise

    try:
        background_tasks.add_task(runner, run_id, slot)
    except Exception as error:
        try:
            fail_queued_run(session_factory, run_id)
        except Exception as failure_error:
            logger.error(
                "analysis_schedule_cleanup_failed",
                extra={
                    "run_id": run_id,
                    "exception_type": type(failure_error).__name__,
                },
            )
        finally:
            slot.release()
        logger.error(
            "analysis_schedule_failed",
            extra={"run_id": run_id, "exception_type": type(error).__name__},
        )
        raise HTTPException(status_code=500, detail="analysis_failed") from None

    return response


@router.get(
    "/{repo_id}/analysis",
    response_model=AnalysisStatusResponse,
)
def get_analysis_status_route(
    repository: Annotated[Repository, Depends(get_owned_repository)],
    database_session: Annotated[Session, Depends(get_db)],
) -> AnalysisStatusResponse:
    """Return the latest run for an owned repository, or an explicit none state."""
    run = database_session.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.repository_id == repository.id)
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .limit(1)
    )
    return _status_response(run)
