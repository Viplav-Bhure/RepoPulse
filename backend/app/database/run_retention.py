"""Prune old terminal analysis runs for one repository."""

import logging
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import AnalysisRun, Repository
from app.database.run_states import RUN_STATUS_COMPLETED, RUN_STATUS_FAILED

logger = logging.getLogger(__name__)

KEEP_COMPLETED_RUNS = 10
KEEP_FAILED_RUNS = 1


@dataclass(frozen=True, slots=True)
class RetentionResult:
    deleted_completed_runs: int
    deleted_failed_runs: int


def prune_runs(
    session_factory: sessionmaker[Session],
    repository_id: int,
    *,
    keep_completed: int = KEEP_COMPLETED_RUNS,
    keep_failed: int = KEEP_FAILED_RUNS,
) -> RetentionResult | None:
    _validate_keep_count("keep_completed", keep_completed)
    _validate_keep_count("keep_failed", keep_failed)

    try:
        with session_factory.begin() as database_session:
            repository = database_session.execute(
                select(Repository.id)
                .where(Repository.id == repository_id)
                .with_for_update()
            ).scalar_one_or_none()
            if repository is None:
                return RetentionResult(0, 0)

            completed_ids = _stale_run_ids(
                database_session,
                repository_id,
                RUN_STATUS_COMPLETED,
                keep_completed,
            )
            failed_ids = _stale_run_ids(
                database_session,
                repository_id,
                RUN_STATUS_FAILED,
                keep_failed,
            )
            deleted_completed = _delete_runs(database_session, completed_ids)
            deleted_failed = _delete_runs(database_session, failed_ids)

        return RetentionResult(deleted_completed, deleted_failed)
    except Exception as error:
        logger.warning("Run retention failed (%s)", type(error).__name__)
        return None


def _validate_keep_count(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer.")
    if value < 0:
        raise ValueError(f"{name} must not be negative.")


def _stale_run_ids(
    database_session: Session,
    repository_id: int,
    status: str,
    keep: int,
) -> list[int]:
    return list(
        database_session.scalars(
            select(AnalysisRun.id)
            .where(
                AnalysisRun.repository_id == repository_id,
                AnalysisRun.status == status,
            )
            .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
            .offset(keep)
        )
    )


def _delete_runs(database_session: Session, run_ids: list[int]) -> int:
    if not run_ids:
        return 0
    result = database_session.execute(
        delete(AnalysisRun).where(AnalysisRun.id.in_(run_ids))
    )
    return max(result.rowcount or 0, 0)
