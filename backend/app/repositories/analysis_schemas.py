"""Response schemas for analysis start and status routes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

AnalysisStatus = Literal["none", "queued", "running", "completed", "failed"]


class AnalysisStartResponse(BaseModel):
    run_id: int
    status: Literal["queued"]


class AnalysisStatusResponse(BaseModel):
    run_id: int | None
    status: AnalysisStatus
    stage: str | None
    warnings: list[dict[str, str]] = Field(default_factory=list)
    error_code: str | None
    error_message: str | None
    created_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    commit_sha: str | None
