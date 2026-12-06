"""Response schemas for analysis start and status routes."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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


class FileResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    path: str
    language: str
    file_kind: str
    loc: int
    functions: int
    classes: int
    imports: int
    complexity: int | None
    coverage: float | None


class FindingResultResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: int
    type: str
    severity: str
    line: int | None
    message: str
    measured_value: int | None
    threshold: int | None


class FileResultsPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FileResultResponse]
    total: int
    limit: int
    offset: int


class FindingResultsPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FindingResultResponse]
    total: int
    limit: int
    offset: int
