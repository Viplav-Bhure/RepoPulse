"""Tests for the pure Tree-sitter metrics extractor."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

from app.analyzer.metrics import (
    JM1FeatureVector,
    PredictionUnitMetrics,
    _extract_metrics_ungated,
    extract_metrics,
)
from app.analyzer.parser import parse_source

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
G0_FIXTURES = REPOSITORY_ROOT / "ml" / "fixtures" / "g0"
SCHEMA_PATH = (
    REPOSITORY_ROOT / "backend" / "app" / "ml" / "artifacts" / "feature_schema.json"
)
PHASE_FIXTURES = Path(__file__).parent / "fixtures"
G0_FEATURE_ALLOWLIST = {
    "e": "G0 fixture Halstead effort; dropped from the final feature subset.",
    "t": "G0 fixture Halstead time; dropped from the final feature subset.",
}


def _g0_values(unit: PredictionUnitMetrics) -> dict[str, int | float]:
    return {
        **unit.features.as_g0_dict(),
        **unit.line_types.as_g0_dict(),
    }


def test_g0_fixture_expectations_are_reproduced() -> None:
    case_directories = sorted(G0_FIXTURES.iterdir())
    assert len(case_directories) == 13
    dropped_features_seen: set[str] = set()

    for case_directory in case_directories:
        source_path = next(case_directory.glob("source.*"))
        expected = json.loads(
            (case_directory / "expected.json").read_text(encoding="utf-8")
        )
        result = _extract_metrics_ungated(source_path.read_bytes(), source_path.name)
        assert result.usable
        assert [unit.name for unit in result.units] == expected["unit_names"]
        assert ("<module>" in [unit.name for unit in result.units]) is expected[
            "module_qualifies"
        ]

        expected_by_unit: dict[str, dict[str, int | float]] = {}
        for section in ("features", "hand_computed_counts"):
            for unit_name, unit_features in expected.get(section, {}).items():
                merged_features = expected_by_unit.setdefault(unit_name, {})
                for feature_name, expected_value in unit_features.items():
                    assert feature_name not in merged_features
                    merged_features[feature_name] = expected_value

        actual_units = {unit.name: _g0_values(unit) for unit in result.units}
        checked_feature_values = 0
        for unit_name, feature_values in expected_by_unit.items():
            assert unit_name in actual_units, f"{case_directory.name}: {unit_name}"
            for feature_name, expected_value in feature_values.items():
                if feature_name not in actual_units[unit_name]:
                    assert feature_name in G0_FEATURE_ALLOWLIST, (
                        f"{case_directory.name}: unexpected feature {feature_name}"
                    )
                    dropped_features_seen.add(feature_name)
                    continue
                assert actual_units[unit_name][feature_name] == pytest.approx(
                    expected_value
                ), f"{case_directory.name}: {unit_name}.{feature_name}"
                checked_feature_values += 1
        if any(expected_by_unit.values()):
            assert checked_feature_values > 0, (
                f"{case_directory.name}: no expected feature values checked"
            )

    assert dropped_features_seen == set(G0_FEATURE_ALLOWLIST)


@pytest.mark.parametrize(
    ("relative_path", "functions", "classes", "imports", "complexity"),
    [
        ("py_basic/source.py", 2, 1, 1, 2),
        ("js_basic/source.js", 2, 1, 1, 2),
        ("ts_basic/source.ts", 2, 1, 1, 2),
        ("ts_basic/component.tsx", 0, 0, 1, None),
    ],
)
def test_phase_24_language_fixtures(
    relative_path: str,
    functions: int,
    classes: int,
    imports: int,
    complexity: int | None,
) -> None:
    source_path = PHASE_FIXTURES / relative_path
    result = extract_metrics(source_path.read_bytes(), source_path.name)

    assert result.usable
    assert result.file_metrics is not None
    assert result.file_metrics.functions == functions
    assert result.file_metrics.classes == classes
    assert result.file_metrics.imports == imports
    assert result.file_metrics.complexity == complexity
    line_types = result.file_metrics.line_types
    assert result.file_metrics.loc == (
        line_types.code_only
        + line_types.comment_only
        + line_types.blank
        + line_types.code_and_comment
    )


def test_supported_files_in_mixed_phase_fixture_are_analyzed() -> None:
    for relative_path in (
        "mixed_langs/app.py",
        "mixed_langs/util.js",
        "mixed_langs/widget.tsx",
    ):
        source_path = PHASE_FIXTURES / relative_path
        result = extract_metrics(source_path.read_bytes(), source_path.name)
        assert result.usable
        assert result.file_metrics is not None


def test_python_else_elif_and_boolean_operator_complexity() -> None:
    source = (
        b"def choose(a, b, c):\n"
        b"    if a and b:\n"
        b"        return 1\n"
        b"    elif c:\n"
        b"        return 2\n"
        b"    else:\n"
        b"        return 3\n"
    )
    result = extract_metrics(source, "choose.py")

    assert result.units[0].features.v_g == 4
    assert result.definitions[0].complexity == 4


def test_python_comprehension_for_and_if_are_decisions() -> None:
    source = b"def select(items):\n    return [item for item in items if item]\n"
    result = extract_metrics(source, "select.py")

    assert result.definitions[0].complexity == 3


def test_python_match_default_guard_and_cases() -> None:
    default_only = b"def choose(value):\n    match value:\n        case _: return 0\n"
    guarded_and_literal = (
        b"def choose(value, enabled):\n"
        b"    match value:\n"
        b"        case _ if enabled: return 1\n"
        b"        case 1: return 2\n"
    )

    assert extract_metrics(default_only, "default.py").definitions[0].complexity == 1
    assert (
        extract_metrics(guarded_and_literal, "guarded.py").definitions[0].complexity
        == 4
    )


@pytest.mark.parametrize("language", ["javascript", "typescript"])
def test_javascript_else_if_and_switch_default_complexity(language: str) -> None:
    extension = "js" if language == "javascript" else "ts"
    parameter_annotation = ": number" if language == "typescript" else ""
    return_annotation = ": number" if language == "typescript" else ""
    source = (
        f"function choose(value{parameter_annotation}){return_annotation} {{".encode()
        + b" if (value === 1) return 1; else if (value === 2) return 2;"
        + b" else { switch (value) { case 3: return 3; case 4: return 4;"
        + b" default: return 0; } } }"
    )
    result = extract_metrics(source, f"choose.{extension}")

    assert result.parse_error_count == 0
    assert result.definitions[0].complexity == 5


@pytest.mark.parametrize("extension", ["js", "ts"])
def test_short_circuit_counts_but_optional_chaining_does_not(extension: str) -> None:
    annotation = ": boolean" if extension == "ts" else ""
    source = (
        f"function check(obj, enabled){annotation} {{".encode()
        + b" if (enabled && obj?.value) return true; return false; }"
    )
    result = extract_metrics(source, f"check.{extension}")

    assert result.definitions[0].complexity == 3
    assert result.units[0].features.v_g == 3


def test_tsx_function_complexity_with_jsx_body() -> None:
    source = (
        b"function View(props: { enabled: boolean }) { "
        b"if (props.enabled) { return <div>{props.enabled}</div>; } "
        b"return <span />; }"
    )
    result = extract_metrics(source, "view.tsx")

    assert result.definitions[0].complexity == 2
    assert result.units[0].features.v_g == 2


def test_ts_overload_signature_is_not_a_definition() -> None:
    source = (
        b"class Handler { handle(value: string): string; "
        b"handle(value: string) { if (value) return value; return ''; } }\n"
    )
    result = extract_metrics(source, "handler.ts")

    assert result.file_metrics is not None
    assert result.file_metrics.functions == 1
    assert result.file_metrics.complexity == 2
    assert [definition.name for definition in result.definitions] == ["handle"]


@pytest.mark.parametrize(
    ("file_name", "source"),
    [
        (
            "callback.ts",
            "const make = () => run(async () => { return 1; });\n",
        ),
        (
            "promise.ts",
            "const make = () => new Promise(resolve => { resolve(1); });\n",
        ),
        (
            "nested_callback.ts",
            "const make = () => run(() => new Promise(resolve => { resolve(1); }));\n",
        ),
        (
            "assertion.ts",
            "const make = (() => value => { return value; }) as Handler;\n",
        ),
        (
            "double_assertion.ts",
            "export const make = (() => value => { return value; }) "
            "as unknown as Handler;\n",
        ),
        (
            "returned_arrow.ts",
            "const make = () => value => { return value; };\n",
        ),
        (
            "returned_arrow_export.ts",
            "export const make = () => value => { return value; };\n",
        ),
    ],
)
def test_block_arrow_inside_expression_arrow_is_a_prediction_unit(
    file_name: str, source: str
) -> None:
    result = _extract_metrics_ungated(source.encode("utf-8"), file_name)

    assert result.usable
    assert [
        (unit.name, unit.kind, unit.start_line, unit.end_line)
        for unit in result.units
        if unit.kind != "module"
    ] == [("<anonymous>", "function", 1, 1)]


def test_nested_definitions_have_records_and_outer_complexity_includes_inner() -> None:
    source = (
        b"def outer():\n"
        b"    def inner():\n"
        b"        if condition:\n"
        b"            return 1\n"
        b"    return inner()\n"
    )
    result = extract_metrics(source, "nested.py")

    assert result.file_metrics is not None
    assert result.file_metrics.functions == 2
    assert result.file_metrics.complexity == 2
    assert [
        (item.name, item.start_line, item.end_line, item.loc, item.complexity)
        for item in result.definitions
    ] == [("outer", 1, 5, 5, 2), ("inner", 2, 4, 3, 2)]
    assert [unit.name for unit in result.units] == ["outer"]
    assert result.units[0].features.v_g == 2


def test_module_level_unit_is_not_a_function_or_file_complexity() -> None:
    source = b"if enabled:\n    activate()\n"
    result = extract_metrics(source, "module.py")

    assert result.file_metrics is not None
    assert result.file_metrics.functions == 0
    assert result.file_metrics.complexity is None
    assert [unit.name for unit in result.units] == ["<module>"]
    assert result.units[0].features.v_g == 2


def test_unusable_result_has_no_metrics_or_vectors_and_keeps_error_count() -> None:
    source = b"def broken(:\n    return 1\n???\n???\n"
    result = extract_metrics(source, "broken.py")

    assert not result.usable
    assert result.parse_error_count >= 2
    assert result.file_metrics is None
    assert result.definitions == ()
    assert result.units == ()


def test_tolerated_parse_error_keeps_metrics_and_error_count() -> None:
    result = extract_metrics(b"def broken()\n    return 1\n", "broken.py")

    assert result.usable
    assert result.parse_error_count == 1
    assert result.file_metrics is not None


def test_crlf_and_lf_produce_identical_metrics() -> None:
    lf = b"def choose(value):\n    if value:\n        return 1\n    return 0\n"
    crlf = lf.replace(b"\n", b"\r\n")

    assert extract_metrics(lf, "choose.py") == extract_metrics(crlf, "choose.py")


def test_physical_lines_match_g0_for_unicode_separators_and_form_feed() -> None:
    source_text = "activate() # note\u2028continued\fmore\r\n"
    source = source_text.encode("utf-8")
    # Literal expectations were captured from the pre-S5b ml/g0_extractor.
    g0_expected = {
        "loc": 3,
        "lOCode": 0,
        "lOComment": 0,
        "lOBlank": 0,
        "locCodeAndComment": 1,
    }
    result = extract_metrics(source, "source.py")
    parsed = parse_source(source, "source.py")

    assert result.file_metrics is not None
    assert result.file_metrics.loc == g0_expected["loc"]
    assert result.file_metrics.line_types.as_g0_dict() == {
        key: g0_expected[key]
        for key in ("lOCode", "lOComment", "lOBlank", "locCodeAndComment")
    }
    assert result.units[0].features.loc == g0_expected["loc"]
    assert result.units[0].line_types.as_g0_dict() == {
        key: g0_expected[key]
        for key in ("lOCode", "lOComment", "lOBlank", "locCodeAndComment")
    }
    assert result.units[0].end_line == g0_expected["loc"]
    assert result.units[0].start_line == parsed.tree.root_node.start_point.row + 1
    assert result.units[0].end_line != parsed.tree.root_node.end_point.row + 1


def test_utf8_bom_is_preserved_and_parses_without_errors() -> None:
    source = b"def choose(value):\n    return value\n"
    result = extract_metrics(b"\xef\xbb\xbf" + source, "bom.py")
    without_bom = extract_metrics(source, "bom.py")

    assert result.parse_error_count == 0
    assert result.file_metrics is not None
    assert result.file_metrics.functions == 1
    assert result.file_metrics.loc == 2
    assert result.definitions[0].complexity == 1
    assert result.file_metrics == without_bom.file_metrics
    assert result.definitions == without_bom.definitions
    assert result.units == without_bom.units


def test_feature_schema_order_and_frozen_results() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    expected_names = [feature["name"] for feature in schema["features"]]
    field_names = [
        "loc",
        "v(g)",
        "uniq_Op",
        "uniq_Opnd",
        "total_Op",
        "total_Opnd",
        "n",
        "v",
        "l",
        "d",
        "i",
        "b",
    ]

    assert expected_names == field_names
    assert [field.name for field in fields(JM1FeatureVector)] == [
        "loc",
        "v_g",
        "uniq_op",
        "uniq_opnd",
        "total_op",
        "total_opnd",
        "n",
        "v",
        "level",
        "d",
        "i",
        "b",
    ]
    result = extract_metrics(b"def f():\n    return 1\n", "f.py")
    assert result.file_metrics is not None
    with pytest.raises(FrozenInstanceError):
        result.file_metrics.loc = 0  # type: ignore[misc]


def test_importing_metrics_does_not_import_app_config_in_clean_process() -> None:
    code = (
        "import sys\n"
        "import app.analyzer.metrics\n"
        "raise SystemExit(1 if 'app.config' in sys.modules else 0)\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPOSITORY_ROOT / "backend",
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
