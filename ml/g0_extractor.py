"""G0 Tree-sitter extractor for Python, JavaScript, and TypeScript."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from math import log2
from pathlib import Path

from tree_sitter import Node

_BACKEND_PATH = str(Path(__file__).resolve().parents[1] / "backend")
if _BACKEND_PATH not in sys.path:
    sys.path.append(_BACKEND_PATH)

from app.analyzer.metrics import (  # noqa: E402
    PredictionUnitMetrics,
    _extract_metrics_ungated,
)
from app.analyzer.parser import parse_source  # noqa: E402

SOURCE_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
}
SKIP_DIRECTORIES = frozenset(
    {".git", "node_modules", "dist", "build", ".next", "__pycache__", "venv", ".venv"}
)
MINIFIED_SUFFIXES = (
    ".min.js",
    ".min.jsx",
    ".min.mjs",
    ".min.cjs",
    ".min.ts",
    ".min.tsx",
)

_CONTROL_FLOW_NODES = {
    "for_statement",
    "if_statement",
    "match_statement",
    "try_statement",
    "while_statement",
}
_JS_FUNCTION_NODES = {
    "function_declaration",
    "function_expression",
    "generator_function",
    "generator_function_declaration",
    "arrow_function",
    "method_definition",
}
_JS_MODULE_EXCLUDED_NODES = {
    "decorator",
    "export_statement",
    "import_statement",
}
_JS_CONTROL_FLOW_NODES = {
    "do_statement",
    "for_in_statement",
    "for_statement",
    "if_statement",
    "switch_statement",
    "try_statement",
    "while_statement",
}
_JS_IDENTIFIER_NODES = {
    "identifier",
    "private_property_identifier",
    "property_identifier",
    "shorthand_property_identifier",
    "shorthand_property_identifier_pattern",
    "type_identifier",
}
NodeRange = tuple[int, int, int, int]


@dataclass(frozen=True)
class Unit:
    name: str
    kind: str
    start_line: int
    end_line: int
    node: Node = field(repr=False, compare=False)
    language: str = "python"
    external_name_node: Node | None = field(default=None, repr=False, compare=False)
    excluded_ranges: tuple[NodeRange, ...] = field(
        default=(), repr=False, compare=False
    )


def _parse_python(source: str) -> Node:
    return parse_source(source.encode("utf-8"), "source.py").tree.root_node


def _parse_javascript(source: str, language: str) -> Node:
    if language == "javascript":
        file_name = "source.js"
    elif language == "typescript":
        file_name = "source.ts"
    else:
        file_name = "source.tsx"
    return parse_source(source.encode("utf-8"), file_name).tree.root_node


def _node_range(node: Node) -> NodeRange:
    return (
        node.start_byte,
        node.end_byte,
        node.start_point.row + 1,
        node.end_point.row + 1,
    )


def _walk(
    node: Node, excluded_ranges: frozenset[tuple[int, int]] = frozenset()
) -> Iterable[Node]:
    if (node.start_byte, node.end_byte) in excluded_ranges:
        return
    yield node
    for child in node.children:
        yield from _walk(child, excluded_ranges)


def _module_level_qualifies(root: Node) -> bool:
    def contains_qualifying_node(node: Node) -> bool:
        if node.type in {"decorator", "function_definition"}:
            return False
        if node.type in _CONTROL_FLOW_NODES or node.type == "call":
            return True
        return any(contains_qualifying_node(child) for child in node.children)

    return contains_qualifying_node(root)


def _js_function_name(node: Node, parent: Node | None) -> tuple[str, Node | None]:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return name_node.text.decode("utf-8"), None
    if node.type == "method_definition":
        return "<anonymous>", None
    if parent is not None and parent.type == "variable_declarator":
        binding = parent.child_by_field_name("name")
        if binding is not None and binding.type in _JS_IDENTIFIER_NODES:
            return binding.text.decode("utf-8"), binding
    return "<anonymous>", None


def _js_module_level_qualifies(root: Node) -> bool:
    def contains_qualifying_node(node: Node) -> bool:
        if node.type in _JS_MODULE_EXCLUDED_NODES:
            return False
        if node.type in _JS_FUNCTION_NODES:
            body = node.child_by_field_name("body")
            if body is not None and body.type == "statement_block":
                return False
        if node.type in _JS_CONTROL_FLOW_NODES or node.type == "call_expression":
            return True
        return any(contains_qualifying_node(child) for child in node.children)

    return contains_qualifying_node(root)


def module_level_qualifies(source: str, file_path: str | Path = "source.py") -> bool:
    """Return whether code outside prediction units qualifies as a unit."""
    result = _extract_metrics_ungated(source.encode("utf-8"), file_path)
    return any(unit.name == "<module>" for unit in result.units)


def find_units(source: str, file_path: str | Path = "source.py") -> list[Unit]:
    """Find outermost function-like nodes and an optional qualifying module unit."""
    path = Path(file_path)
    language = SOURCE_EXTENSIONS.get(path.suffix.lower())
    if language not in {"python", "javascript", "typescript", "tsx"}:
        raise ValueError(f"Unsupported source extension: {path.suffix or '(none)'}")

    if language != "python":
        root = _parse_javascript(source, language)
        function_nodes: list[tuple[Node, Node | None]] = []

        def collect_outermost(node: Node, parent: Node | None = None) -> None:
            if node.type in _JS_FUNCTION_NODES:
                body = node.child_by_field_name("body")
                if body is not None and body.type == "statement_block":
                    function_nodes.append((node, parent))
                    return
            for child in node.children:
                collect_outermost(child, node)

        collect_outermost(root)
        units = []
        for node, parent in function_nodes:
            name, external_name_node = _js_function_name(node, parent)
            units.append(
                Unit(
                    name=name,
                    kind="method" if node.type == "method_definition" else "function",
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                    node=node,
                    language=language,
                    external_name_node=external_name_node,
                )
            )

        if _js_module_level_qualifies(root):
            excluded = tuple(_node_range(node) for node, _ in function_nodes)
            units.append(
                Unit(
                    name="<module>",
                    kind="module",
                    start_line=1,
                    end_line=len(source.splitlines()),
                    node=root,
                    language=language,
                    excluded_ranges=excluded,
                )
            )
        return units

    root = _parse_python(source)
    function_nodes: list[Node] = []

    def collect_outermost(node: Node) -> None:
        if node.type == "function_definition":
            function_nodes.append(node)
            return
        for child in node.children:
            collect_outermost(child)

    collect_outermost(root)
    units = [
        Unit(
            name=(node.child_by_field_name("name").text or b"").decode("utf-8"),
            kind="function",
            start_line=node.start_point.row + 1,
            end_line=node.end_point.row + 1,
            node=node,
        )
        for node in function_nodes
    ]

    if _module_level_qualifies(root):
        excluded = tuple(
            _node_range(node)
            for node in _walk(root)
            if node.type in {"decorator", "function_definition"}
        )
        line_count = len(source.splitlines())
        units.append(
            Unit(
                name="<module>",
                kind="module",
                start_line=1,
                end_line=line_count,
                node=root,
                excluded_ranges=excluded,
            )
        )
    return units


def derive_halstead_features(
    uniq_op: int,
    uniq_opnd: int,
    total_op: int,
    total_opnd: int,
) -> dict[str, int | float]:
    """Calculate the retained Halstead fields using the recorded zero rules."""
    vocabulary = uniq_op + uniq_opnd
    length = total_op + total_opnd
    volume = length * log2(vocabulary) if vocabulary else 0.0
    if uniq_opnd == 0:
        difficulty = level = intelligence = 0.0
    else:
        difficulty = (uniq_op / 2) * (total_opnd / uniq_opnd)
        level = 1 / difficulty if difficulty else 0.0
        intelligence = volume / difficulty if difficulty else 0.0
    effort = difficulty * volume
    return {
        "n": length,
        "v": volume,
        "l": level,
        "d": difficulty,
        "i": intelligence,
        "e": effort,
        "b": volume / 3000,
        "t": effort / 18,
    }


def _file_name_for_language(language: str) -> str:
    suffixes = {
        "python": ".py",
        "javascript": ".js",
        "typescript": ".ts",
        "tsx": ".tsx",
    }
    try:
        return f"source{suffixes[language]}"
    except KeyError as error:
        raise ValueError(f"Unsupported unit language: {language}") from error


def _feature_values(unit: PredictionUnitMetrics) -> dict[str, int | float]:
    features = unit.features
    values = features.as_g0_dict()
    effort = features.d * features.v
    values["e"] = effort
    values["t"] = effort / 18
    values.update(unit.line_types.as_g0_dict())
    return values


def features_for_unit(source: str, unit: Unit) -> dict[str, int | float]:
    metrics = _extract_metrics_ungated(
        source.encode("utf-8"), _file_name_for_language(unit.language)
    )
    matches = [
        candidate
        for candidate in metrics.units
        if (
            candidate.name,
            candidate.start_line,
            candidate.end_line,
        )
        == (unit.name, unit.start_line, unit.end_line)
    ]
    if len(matches) != 1:
        raise ValueError(
            "Expected exactly one metrics unit matching "
            f"{unit.name!r} at lines {unit.start_line}-{unit.end_line}; "
            f"found {len(matches)}."
        )
    return _feature_values(matches[0])


def _language_for_path(path: Path) -> str | None:
    return SOURCE_EXTENSIONS.get(path.suffix.lower())


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as source_file:
            return b"\0" in source_file.read(8192)
    except OSError:
        return True


def discover_files(root: str | Path) -> list[Path]:
    """Discover supported, non-binary files without entering ignored directories."""
    root_path = Path(root)
    if root_path.is_file():
        candidates = [root_path]
    else:
        candidates = []
        for directory, directory_names, filenames in os.walk(
            root_path, followlinks=False
        ):
            current = Path(directory)
            directory_names[:] = [
                name
                for name in directory_names
                if name not in SKIP_DIRECTORIES and not (current / name).is_symlink()
            ]
            candidates.extend(current / name for name in filenames)

    return sorted(
        path
        for path in candidates
        if _language_for_path(path)
        and not path.name.lower().endswith(".d.ts")
        and not path.is_symlink()
        and not path.name.lower().endswith(MINIFIED_SUFFIXES)
        and not _is_binary(path)
    )


def extract_file(path: str | Path) -> dict[str, object]:
    """Extract feature vectors for one supported source file."""
    file_path = Path(path)
    language = _language_for_path(file_path)
    if language not in {"python", "javascript", "typescript", "tsx"}:
        raise ValueError(
            f"Unsupported source extension: {file_path.suffix or '(none)'}"
        )
    metrics = _extract_metrics_ungated(file_path.read_bytes(), file_path)
    return {
        "path": str(file_path),
        "units": [
            {
                "name": unit.name,
                "kind": unit.kind,
                "start_line": unit.start_line,
                "end_line": unit.end_line,
                "features": _feature_values(unit),
            }
            for unit in metrics.units
        ],
    }


def main() -> None:
    argument_parser = argparse.ArgumentParser(description=__doc__)
    argument_parser.add_argument("path", type=Path)
    root = argument_parser.parse_args().path
    paths = discover_files(root)
    if root.is_file() and not paths:
        paths = [root]
    for path in paths:
        try:
            result = extract_file(path)
        except ValueError as error:
            result = {"path": str(path), "error": str(error)}
        print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
