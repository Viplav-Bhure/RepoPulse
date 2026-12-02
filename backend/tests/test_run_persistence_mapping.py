"""Import-safe tests for pipeline-result database row mapping."""

from app.analyzer.discovery import (
    DiscoveredFile,
    DiscoveryWarning,
    FileKind,
    Language,
)
from app.analyzer.metrics import FileMetrics, LineTypeCounts, MetricsResult
from app.analyzer.pipeline import PipelineFileResult, PipelineResult, PipelineWarning
from app.analyzer.static_rules import StaticFinding
from app.database.run_persistence import (
    _file_values,
    _finding_values,
    serialize_pipeline_warnings,
)
from app.github.workspace import CleanupWarning
from app.security.types import SecurityFinding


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


def test_file_rows_map_supported_fixtures_and_nullable_values() -> None:
    files = (
        _file_result(
            "mixed_langs/widget.tsx",
            "typescript",
            "source",
            complexity=3,
        ),
        _file_result(
            "js_basic/source.js",
            "javascript",
            "test",
            complexity=None,
        ),
        _file_result(
            "py_basic/source.py",
            "python",
            "source",
            complexity=2,
        ),
    )

    rows = list(_file_values(41, files))

    assert [row["path"] for row in rows] == [
        "js_basic/source.js",
        "mixed_langs/widget.tsx",
        "py_basic/source.py",
    ]
    assert rows[0] == {
        "analysis_id": 41,
        "path": "js_basic/source.js",
        "language": "javascript",
        "file_kind": "test",
        "loc": 12,
        "functions": 0,
        "classes": 1,
        "imports": 2,
        "complexity": None,
        "coverage": None,
    }
    assert rows[1]["language"] == "typescript"
    assert rows[2]["language"] == "python"


def test_finding_rows_keep_masked_excerpt_only_for_security_findings() -> None:
    path = "py_basic/source.py"
    pipeline_file = _file_result(
        path,
        "python",
        "source",
        complexity=2,
        static_findings=(
            StaticFinding(
                type="high_complexity",
                severity="LOW",
                path=path,
                line=4,
                message="High complexity threshold exceeded.",
                measured_value=12,
                threshold=10,
            ),
        ),
        security_findings=(
            SecurityFinding(
                type="hardcoded_secret",
                severity="HIGH",
                path=path,
                line=7,
                message="Hardcoded Secret - API_TOKEN",
                masked_excerpt='API_TOKEN = "[REDACTED]"',
            ),
        ),
    )

    rows = list(_finding_values((pipeline_file,), {path: 99}))

    assert rows == [
        {
            "file_id": 99,
            "type": "high_complexity",
            "severity": "LOW",
            "line": 4,
            "message": "High complexity threshold exceeded.",
            "measured_value": 12,
            "threshold": 10,
            "masked_excerpt": None,
        },
        {
            "file_id": 99,
            "type": "hardcoded_secret",
            "severity": "HIGH",
            "line": 7,
            "message": "Hardcoded Secret - API_TOKEN",
            "measured_value": None,
            "threshold": None,
            "masked_excerpt": 'API_TOKEN = "[REDACTED]"',
        },
    ]


def test_pipeline_warnings_serialize_all_warning_types() -> None:
    result = PipelineResult(
        success=False,
        commit_sha=None,
        files=(),
        warnings=(
            DiscoveryWarning(
                stage="discovery",
                code="unsupported_files",
                message="Unsupported files were found.",
            ),
            PipelineWarning(
                stage="security",
                code="security_finding_cap",
                message="Only the first security findings are shown.",
            ),
            CleanupWarning(
                stage="cleanup",
                code="cleanup_failed",
                message="Temporary files could not be fully removed.",
            ),
        ),
        stage="security",
        error_code="analysis_failed",
        error_message="Repository analysis failed.",
    )

    assert serialize_pipeline_warnings(result) == [
        {
            "stage": "discovery",
            "code": "unsupported_files",
            "message": "Unsupported files were found.",
        },
        {
            "stage": "security",
            "code": "security_finding_cap",
            "message": "Only the first security findings are shown.",
        },
        {
            "stage": "cleanup",
            "code": "cleanup_failed",
            "message": "Temporary files could not be fully removed.",
        },
    ]
