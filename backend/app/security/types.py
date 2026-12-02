"""Public immutable types for in-memory security scanning."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

SecurityFindingType = Literal["hardcoded_secret", "unsafe_function_usage"]
SecuritySeverity = Literal["HIGH", "MEDIUM", "LOW"]
FileKind = Literal["source", "test"]
LanguageName = Literal["python", "javascript", "typescript"]


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    type: SecurityFindingType
    severity: SecuritySeverity
    path: str
    line: int
    message: str
    masked_excerpt: str | None


@dataclass(frozen=True, slots=True)
class SecurityScanResult:
    findings: tuple[SecurityFinding, ...]
    truncation_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SecurityScanLimits:
    max_findings_per_file: int = 100
    max_findings_total: int = 1_000

    def __post_init__(self) -> None:
        for name, value in (
            ("max_findings_per_file", self.max_findings_per_file),
            ("max_findings_total", self.max_findings_total),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer.")


DEFAULT_SECURITY_SCAN_LIMITS: Final = SecurityScanLimits()


@dataclass(frozen=True, slots=True)
class _LocatedFinding:
    finding: SecurityFinding
    source_position: int
