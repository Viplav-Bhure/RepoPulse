"""Focused tests for pure static rules and duplicate scanning."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from app.analyzer.metrics import (
    DefinitionMetrics,
    FileMetrics,
    LineTypeCounts,
    MetricsResult,
)
from app.analyzer.static_rules import (
    DEFAULT_DUPLICATE_SCAN_LIMITS,
    DEFAULT_THRESHOLDS,
    DuplicateScanLimits,
    DuplicateScanner,
    StaticFileInput,
    StaticFinding,
    StaticThresholds,
    check_thresholds,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _metrics(
    *,
    loc: int = 1,
    imports: int = 0,
    definitions: tuple[DefinitionMetrics, ...] = (),
    usable: bool = True,
) -> MetricsResult:
    if not usable:
        return MetricsResult(
            parse_error_count=2,
            usable=False,
            file_metrics=None,
            definitions=(),
            units=(),
        )
    file_metrics = FileMetrics(
        loc=loc,
        line_types=LineTypeCounts(0, 0, 0, 0),
        functions=len(definitions),
        classes=0,
        imports=imports,
        complexity=max((item.complexity for item in definitions), default=None),
    )
    return MetricsResult(
        parse_error_count=0,
        usable=True,
        file_metrics=file_metrics,
        definitions=definitions,
        units=(),
    )


def _file(
    metrics: MetricsResult,
    *,
    path: str = "sample.py",
    kind: str = "source",
    language: str = "python",
) -> StaticFileInput:
    return StaticFileInput(
        path=path,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        language=language,  # type: ignore[arg-type]
        metrics=metrics,
    )


@pytest.mark.parametrize(
    ("rule", "threshold", "finding_type"),
    [
        ("complexity", 10, "high_complexity"),
        ("function_loc", 50, "long_function"),
        ("file_loc", 500, "large_file"),
        ("imports", 20, "too_many_imports"),
    ],
)
def test_threshold_rules_at_boundary_and_severity(
    rule: str, threshold: int, finding_type: str
) -> None:
    for measured in (threshold, threshold + 1, 2 * threshold, 2 * threshold + 1):
        definitions: tuple[DefinitionMetrics, ...] = ()
        loc = 1
        imports = 0
        if rule == "complexity":
            definitions = (DefinitionMetrics("f", 7, 7, 1, measured),)
        elif rule == "function_loc":
            definitions = (DefinitionMetrics("f", 7, 7 + measured - 1, measured, 1),)
        elif rule == "file_loc":
            loc = measured
        else:
            imports = measured

        findings = check_thresholds(
            _file(_metrics(loc=loc, imports=imports, definitions=definitions)),
            DEFAULT_THRESHOLDS,
        )
        if measured == threshold:
            assert findings == ()
            continue

        assert len(findings) == 1
        finding = findings[0]
        assert finding.type == finding_type
        assert finding.measured_value == measured
        assert finding.threshold == threshold
        assert finding.severity == ("LOW" if measured <= 2 * threshold else "MEDIUM")
        assert finding.line == (7 if rule in ("complexity", "function_loc") else None)


def test_threshold_messages_and_file_level_line_are_exact() -> None:
    definitions = (
        DefinitionMetrics("complex", 7, 8, 2, 21),
        DefinitionMetrics("long", 9, 71, 63, 1),
    )
    findings = check_thresholds(
        _file(_metrics(loc=612, imports=25, definitions=definitions)),
        DEFAULT_THRESHOLDS,
    )

    assert [finding.message for finding in findings] == [
        "High complexity - 21 (threshold 10)",
        "Long function - 63 LOC (threshold 50 LOC)",
        "Large file - 612 LOC (threshold 500 LOC)",
        "Too many imports - 25 (threshold 20)",
    ]
    assert [finding.line for finding in findings] == [7, 9, None, None]


def test_nested_definition_records_are_each_reported() -> None:
    definitions = (
        DefinitionMetrics("outer", 1, 20, 20, 12),
        DefinitionMetrics("inner", 4, 9, 6, 21),
    )
    findings = check_thresholds(
        _file(_metrics(definitions=definitions)), DEFAULT_THRESHOLDS
    )

    assert [(finding.line, finding.severity) for finding in findings] == [
        (1, "LOW"),
        (4, "MEDIUM"),
    ]


def test_file_rules_run_when_there_are_no_definitions() -> None:
    findings = check_thresholds(
        _file(_metrics(loc=501, imports=21)), DEFAULT_THRESHOLDS
    )

    assert {finding.type for finding in findings} == {"large_file", "too_many_imports"}
    assert all(finding.line is None for finding in findings)


def test_threshold_rules_apply_to_test_files() -> None:
    metrics = _metrics(loc=501)
    test_file_findings = check_thresholds(
        _file(metrics, kind="test"), DEFAULT_THRESHOLDS
    )

    assert [finding.type for finding in test_file_findings] == ["large_file"]


def test_unusable_metrics_produce_no_findings() -> None:
    assert check_thresholds(_file(_metrics(usable=False)), DEFAULT_THRESHOLDS) == ()


def test_metrics_input_and_findings_are_immutable() -> None:
    finding = check_thresholds(
        _file(_metrics(definitions=(DefinitionMetrics("f", 1, 21, 21, 11),))),
        StaticThresholds(),
    )[0]
    with pytest.raises(FrozenInstanceError):
        finding.line = 2  # type: ignore[misc]


def test_threshold_configuration_rejects_bool_and_negative_values() -> None:
    with pytest.raises(ValueError, match="nonnegative integer"):
        StaticThresholds(complexity=True)
    with pytest.raises(ValueError, match="nonnegative integer"):
        StaticThresholds(imports=-1)


def _add(
    scanner: DuplicateScanner,
    tmp_path: Path,
    path: str,
    source: bytes,
    *,
    kind: str = "source",
    language: str = "python",
) -> None:
    disk_path = tmp_path.joinpath(*path.split("/"))
    disk_path.parent.mkdir(parents=True, exist_ok=True)
    disk_path.write_bytes(source)
    scanner.add_file(path, kind, language, disk_path.read_bytes())  # type: ignore[arg-type]


def _assignment_source(
    name: str = "alpha", literal: str = "1", count: int = 34
) -> bytes:
    return "".join(f"{name} = {literal}\n" for _ in range(count)).encode()


def _scan_pair(
    tmp_path: Path,
    first: bytes,
    second: bytes,
    *,
    limits: DuplicateScanLimits = DEFAULT_DUPLICATE_SCAN_LIMITS,
    first_kind: str = "source",
    second_kind: str = "source",
    first_language: str = "python",
    second_language: str = "python",
) -> tuple[DuplicateScanner, tuple[StaticFinding, ...], tuple[str, ...]]:
    scanner = DuplicateScanner(limits)
    _add(
        scanner,
        tmp_path,
        "a.py" if first_language == "python" else "a.js",
        first,
        kind=first_kind,
        language=first_language,
    )
    _add(
        scanner,
        tmp_path,
        "b.py" if second_language == "python" else "b.js",
        second,
        kind=second_kind,
        language=second_language,
    )
    result = scanner.finish()
    return scanner, result.findings, result.truncation_reasons


def test_exact_duplicate_and_renamed_identifiers_merge_windows(
    tmp_path: Path,
) -> None:
    scanner, findings, reasons = _scan_pair(
        tmp_path, _assignment_source(), _assignment_source("renamed")
    )

    assert reasons == ()
    assert len(findings) == 2
    assert [finding.path for finding in findings] == ["a.py", "b.py"]
    assert all(finding.measured_value == 102 for finding in findings)
    assert findings[0].message == (
        "Duplicate code - 102 matching tokens (minimum 100), also at b.py:1"
    )
    assert scanner.tokens_processed == 204


def test_comments_and_whitespace_are_dropped(tmp_path: Path) -> None:
    first = b"".join(b"alpha = 1  # first comment\n" for _ in range(34))
    second = b"".join(b"alpha=1# different comment\n" for _ in range(34))

    _, findings, _ = _scan_pair(tmp_path, first, second)

    assert len(findings) == 2


def test_literal_values_are_preserved(tmp_path: Path) -> None:
    _, findings, _ = _scan_pair(
        tmp_path, _assignment_source(literal="1"), _assignment_source(literal="2")
    )

    assert findings == ()


@pytest.mark.parametrize(
    ("extension", "first_line", "second_line", "language"),
    [
        ("py", 'text = f"hello {alpha}"', 'text = f"hello {beta}"', "python"),
        (
            "js",
            "const text = `hello ${alpha}`;",
            "const text = `hello ${beta}`;",
            "javascript",
        ),
        (
            "ts",
            "const text = `hello ${alpha}`;",
            "const text = `hello ${beta}`;",
            "typescript",
        ),
    ],
)
def test_f_strings_and_templates_are_single_exact_literals(
    tmp_path: Path,
    extension: str,
    first_line: str,
    second_line: str,
    language: str,
) -> None:
    first = ("\n".join([first_line] * 34) + "\n").encode()
    second = ("\n".join([second_line] * 34) + "\n").encode()
    scanner = DuplicateScanner()

    _add(scanner, tmp_path, f"a.{extension}", first, language=language)
    _add(scanner, tmp_path, f"b.{extension}", second, language=language)

    assert scanner.finish().findings == ()


def test_import_statements_are_excluded(tmp_path: Path) -> None:
    source = b"".join(b"import repeated_module\n" for _ in range(40))
    scanner, findings, reasons = _scan_pair(tmp_path, source, source)

    assert findings == ()
    assert reasons == ()
    assert scanner.tokens_processed == 0


def test_below_minimum_span_is_not_reported(tmp_path: Path) -> None:
    source = _assignment_source(count=33)
    scanner, findings, reasons = _scan_pair(tmp_path, source, source)

    assert scanner.tokens_processed == 198
    assert findings == ()
    assert reasons == ()


def test_same_file_periodic_clones_are_non_overlapping(tmp_path: Path) -> None:
    source = _assignment_source(count=70)
    scanner = DuplicateScanner()
    _add(scanner, tmp_path, "same.py", source)

    findings = scanner.finish().findings

    assert len(findings) == 2
    assert [finding.line for finding in findings] == [1, 35]
    assert all(finding.measured_value == 102 for finding in findings)
    assert findings[0].message.endswith("also at same.py:35")
    assert findings[1].message.endswith("also at same.py:1")


def test_three_matching_files_keep_one_nonoverlapping_peer_per_location(
    tmp_path: Path,
) -> None:
    source = _assignment_source()
    scanner = DuplicateScanner()
    for path in ("a.py", "b.py", "c.py"):
        _add(scanner, tmp_path, path, source)

    findings = scanner.finish().findings

    assert [
        (finding.path, finding.message.rsplit("also at ", 1)[1]) for finding in findings
    ] == [
        ("a.py", "b.py:1"),
        ("b.py", "a.py:1"),
        ("c.py", "a.py:1"),
    ]


def test_kind_and_discovery_language_must_match(tmp_path: Path) -> None:
    source = _assignment_source()
    _, test_kind_findings, _ = _scan_pair(
        tmp_path,
        source,
        source,
        second_kind="test",
    )
    _, language_findings, _ = _scan_pair(
        tmp_path,
        source,
        source,
        second_language="javascript",
    )

    assert test_kind_findings == ()
    assert language_findings == ()


def test_per_file_cap_skips_file_and_reports_reason(tmp_path: Path) -> None:
    limits = DuplicateScanLimits(max_tokens_per_file=2)
    scanner = DuplicateScanner(limits)
    _add(scanner, tmp_path, "a.py", b"value = 1\n")

    result = scanner.finish()

    assert result.findings == ()
    assert result.truncation_reasons == ("file_token_cap",)
    assert scanner.tokens_processed == 0


def test_total_token_cap_skips_file_and_reports_reason(tmp_path: Path) -> None:
    limits = DuplicateScanLimits(max_total_tokens=2)
    scanner = DuplicateScanner(limits)
    _add(scanner, tmp_path, "a.py", b"value = 1\n")

    result = scanner.finish()

    assert result.findings == ()
    assert result.truncation_reasons == ("total_token_cap",)


def test_source_byte_cap_skips_parse_and_reports_reason(tmp_path: Path) -> None:
    scanner = DuplicateScanner(DuplicateScanLimits(max_source_bytes=3))
    _add(scanner, tmp_path, "a.py", b"x=1\n")

    result = scanner.finish()

    assert result.findings == ()
    assert result.truncation_reasons == ("source_byte_cap",)
    assert scanner.files_parsed == 0


def test_unusable_file_is_skipped_without_a_finding(tmp_path: Path) -> None:
    source = b"".join(b"def f(:\n    pass\n" for _ in range(100))
    scanner = DuplicateScanner()
    _add(scanner, tmp_path, "broken.py", source)

    result = scanner.finish()

    assert result.findings == ()
    assert result.truncation_reasons == ("unusable_file",)
    assert scanner.files_parsed == 1


def test_findings_cap_keeps_largest_spans_then_stable_path_order(
    tmp_path: Path,
) -> None:
    limits = DuplicateScanLimits(max_findings=1)
    scanner = DuplicateScanner(limits)
    _add(scanner, tmp_path, "a.py", _assignment_source(count=34))
    _add(scanner, tmp_path, "b.py", _assignment_source(count=34))
    _add(scanner, tmp_path, "c.py", _assignment_source(literal="2", count=50))
    _add(scanner, tmp_path, "d.py", _assignment_source(literal="2", count=50))

    result = scanner.finish()

    assert len(result.findings) == 1
    assert result.findings[0].path == "c.py"
    assert result.findings[0].measured_value == 150
    assert result.truncation_reasons == ("finding_cap",)


def test_truncation_reasons_are_sorted(tmp_path: Path) -> None:
    invalid_source = b"".join(b"def f(:\n    pass\n" for _ in range(10))
    limits = DuplicateScanLimits(max_source_bytes=len(invalid_source) + 1)
    scanner = DuplicateScanner(limits)
    _add(scanner, tmp_path, "a.py", invalid_source)
    _add(scanner, tmp_path, "b.py", b"x = 1\n")

    result = scanner.finish()

    assert result.truncation_reasons == ("source_byte_cap", "unusable_file")


def test_incremental_scanning_matches_single_input_sequence(tmp_path: Path) -> None:
    source = _assignment_source()
    one_at_a_time = DuplicateScanner()
    _add(one_at_a_time, tmp_path, "a.py", source)
    _add(one_at_a_time, tmp_path, "b.py", source)
    incremental_result = one_at_a_time.finish()

    single_pass = DuplicateScanner()
    for path in ("a.py", "b.py"):
        _add(single_pass, tmp_path, path, source)
    single_pass_result = single_pass.finish()

    assert incremental_result == single_pass_result


def test_files_must_be_added_in_ascending_path_order(tmp_path: Path) -> None:
    scanner = DuplicateScanner()
    _add(scanner, tmp_path, "b.py", b"value = 1\n")
    with pytest.raises(ValueError, match="ascending path order"):
        _add(scanner, tmp_path, "a.py", b"value = 1\n")


def test_finish_is_idempotent_and_add_after_finish_fails(tmp_path: Path) -> None:
    scanner = DuplicateScanner()
    _add(scanner, tmp_path, "a.py", b"value = 1\n")

    first = scanner.finish()

    assert scanner.finish() is first
    with pytest.raises(RuntimeError, match="after finish"):
        scanner.add_file("b.py", "source", "python", b"value = 1\n")


def test_importing_static_rules_does_not_load_app_config() -> None:
    code = (
        "import sys; "
        "import app.analyzer.static_rules; "
        "assert 'app.config' not in sys.modules"
    )
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND_ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_output_is_independent_of_python_hash_seed(tmp_path: Path) -> None:
    source_path = tmp_path / "source.py"
    source_path.write_bytes(_assignment_source())
    code = """
import json
import sys
from pathlib import Path
from app.analyzer.static_rules import DuplicateScanner

if "app.config" in sys.modules:
    raise RuntimeError("app.config was loaded")
source = Path(sys.argv[1]).read_bytes()
scanner = DuplicateScanner()
scanner.add_file("a.py", "source", "python", source)
scanner.add_file("b.py", "source", "python", source)
result = scanner.finish()
print(json.dumps({
    "findings": [
        [item.type, item.severity, item.path, item.line, item.message]
        for item in result.findings
    ],
    "reasons": result.truncation_reasons,
}, sort_keys=True))
"""
    outputs = []
    for seed in ("1", "2"):
        environment = os.environ.copy()
        environment["PYTHONHASHSEED"] = seed
        completed = subprocess.run(
            [sys.executable, "-c", code, str(source_path)],
            cwd=BACKEND_ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        outputs.append(completed.stdout)

    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0])["reasons"] == []


def test_default_duplicate_limits_match_approved_caps() -> None:
    assert DEFAULT_DUPLICATE_SCAN_LIMITS == DuplicateScanLimits(
        max_source_bytes=8 * 1024 * 1024,
        max_total_tokens=500_000,
        max_tokens_per_file=100_000,
        max_findings=1_000,
        minimum_span_tokens=100,
    )
