# Import ml.g0_extractor before app.*; it adds <repo>/backend to sys.path.
from collections.abc import Sequence
from pathlib import Path

import pytest
from ml.g0_extractor import Unit, features_for_unit, find_units

from app.analyzer.metrics import PredictionUnitMetrics, _extract_metrics_ungated

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
G0_FIXTURES = REPOSITORY_ROOT / "ml" / "fixtures" / "g0"
G0_SOURCES = tuple(
    sorted(
        G0_FIXTURES.glob("*/source.*"),
        key=lambda path: (path.parent.name, path.name),
    )
)
HAND_WRITTEN_SOURCES = (
    (
        "sample.py",
        "def compute(value):\n"
        "    def nested():\n"
        "        return value + 1\n"
        "    return nested()\n"
        "compute(1)\n",
    ),
    (
        "sample.js",
        "function compute(value) { return value + 1; }\ncompute(1);\n",
    ),
    (
        "sample.ts",
        "function compute(value: number): number { return value + 1; }\ncompute(1);\n",
    ),
)
NESTED_ARROW_SOURCES = (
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
)


def _boundaries(
    units: Sequence[Unit | PredictionUnitMetrics],
) -> list[tuple[str, str, int, int]]:
    return [(unit.name, unit.kind, unit.start_line, unit.end_line) for unit in units]


@pytest.mark.parametrize("source_path", G0_SOURCES, ids=lambda path: path.parent.name)
def test_g0_fixture_unit_boundaries_match_metrics(source_path: Path) -> None:
    source_bytes = source_path.read_bytes()
    source = source_bytes.decode("utf-8", errors="replace")
    adapter_units = find_units(source, source_path)
    metric_units = _extract_metrics_ungated(source_bytes, source_path.name).units

    assert _boundaries(adapter_units) == _boundaries(metric_units)


@pytest.mark.parametrize(("file_name", "source"), HAND_WRITTEN_SOURCES)
def test_hand_written_unit_boundaries_match_metrics(
    file_name: str, source: str
) -> None:
    adapter_units = find_units(source, file_name)
    metric_units = _extract_metrics_ungated(source.encode("utf-8"), file_name).units

    assert _boundaries(adapter_units) == _boundaries(metric_units)


@pytest.mark.parametrize(("file_name", "source"), NESTED_ARROW_SOURCES)
def test_block_arrow_inside_expression_arrow_matches_metrics(
    file_name: str, source: str
) -> None:
    adapter_units = find_units(source, file_name)
    metric_units = _extract_metrics_ungated(source.encode("utf-8"), file_name).units

    assert _boundaries(adapter_units) == _boundaries(metric_units)


def test_features_for_unit_rejects_ambiguous_metrics_match() -> None:
    source = "function same() {} function same() {}"
    units = find_units(source, "source.js")

    assert len(units) == 2
    with pytest.raises(ValueError, match="found 2"):
        features_for_unit(source, units[0])
