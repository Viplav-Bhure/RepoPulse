"""Stateful, parse-once entry point for bounded security analysis."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.analyzer.parser import parse_source
from app.security._syntax import validate_grammar
from app.security.secrets import detect_secrets
from app.security.types import (
    DEFAULT_SECURITY_SCAN_LIMITS,
    FileKind,
    LanguageName,
    SecurityScanLimits,
    SecurityScanResult,
    _LocatedFinding,
)
from app.security.unsafe_patterns import detect_unsafe_patterns


@dataclass(slots=True)
class SecurityScanner:
    limits: SecurityScanLimits = DEFAULT_SECURITY_SCAN_LIMITS
    _findings: list[_LocatedFinding] = field(
        default_factory=list, init=False, repr=False
    )
    _truncation_reasons: set[str] = field(default_factory=set, init=False, repr=False)
    _last_path: str | None = field(default=None, init=False, repr=False)
    _finished: bool = field(default=False, init=False, repr=False)
    _result: SecurityScanResult | None = field(default=None, init=False, repr=False)

    def add_file(
        self,
        path: str,
        kind: FileKind,
        language: LanguageName,
        source_bytes: bytes,
    ) -> None:
        if self._finished:
            raise RuntimeError("Cannot add a file after finish().")
        if not isinstance(source_bytes, bytes):
            raise TypeError("source_bytes must be bytes.")
        if not path:
            raise ValueError("path must not be empty.")
        if self._last_path is not None and path <= self._last_path:
            raise ValueError("Files must be added in strictly ascending path order.")
        if kind not in ("source", "test"):
            raise ValueError("kind must be 'source' or 'test'.")
        if language not in ("python", "javascript", "typescript"):
            raise ValueError("language must be a discovery language value.")
        self._last_path = path

        parsed = parse_source(source_bytes, path)
        parsed_language = "typescript" if parsed.language == "tsx" else parsed.language
        if parsed_language != language:
            raise ValueError(
                f"Discovered language {language!r} does not match parser language "
                f"{parsed.language!r} for {path!r}."
            )
        if not parsed.usable:
            self._truncation_reasons.add("unusable_file")
            return

        comments = validate_grammar(parsed)
        findings = list(detect_secrets(parsed, path, kind, comments))
        findings.extend(detect_unsafe_patterns(parsed, path, comments))
        findings.sort(key=self._cap_sort_key)
        if len(findings) > self.limits.max_findings_per_file:
            self._truncation_reasons.add("file_finding_cap")
            findings = findings[: self.limits.max_findings_per_file]
        findings.sort(key=self._output_sort_key)

        remaining = self.limits.max_findings_total - len(self._findings)
        if len(findings) > remaining:
            self._truncation_reasons.add("finding_cap")
            findings = findings[:remaining]
        self._findings.extend(findings)

    def finish(self) -> SecurityScanResult:
        if self._result is not None:
            return self._result
        if self._finished:
            raise RuntimeError("Security scan was already finalized.")
        self._finished = True
        self._findings.sort(key=self._global_output_sort_key)
        self._result = SecurityScanResult(
            findings=tuple(item.finding for item in self._findings),
            truncation_reasons=tuple(sorted(self._truncation_reasons)),
        )
        return self._result

    @staticmethod
    def _cap_sort_key(
        item: _LocatedFinding,
    ) -> tuple[int, int, str, str, int]:
        finding = item.finding
        severity_order = 0 if finding.severity == "HIGH" else 1
        return (
            severity_order,
            finding.line,
            finding.type,
            finding.message,
            item.source_position,
        )

    @staticmethod
    def _output_sort_key(item: _LocatedFinding) -> tuple[int, str, str, int]:
        finding = item.finding
        return (
            finding.line,
            finding.type,
            finding.message,
            item.source_position,
        )

    @staticmethod
    def _global_output_sort_key(
        item: _LocatedFinding,
    ) -> tuple[str, int, str, str, int]:
        finding = item.finding
        return (
            finding.path,
            finding.line,
            finding.type,
            finding.message,
            item.source_position,
        )
