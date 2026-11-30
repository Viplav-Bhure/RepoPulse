"""Pure Tree-sitter metrics for one Python, JavaScript, or TypeScript source file."""

from __future__ import annotations

import keyword
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from math import log2
from pathlib import Path
from typing import Literal

from tree_sitter import Node

from app.analyzer.parser import ParseResult, parse_source

LanguageName = Literal["python", "javascript", "typescript", "tsx"]
SourceRange = tuple[int, int]
LineRange = tuple[int, int]

_FUNCTION_TYPES: dict[LanguageName, frozenset[str]] = {
    "python": frozenset({"function_definition", "lambda"}),
    "javascript": frozenset(
        {
            "arrow_function",
            "function_declaration",
            "function_expression",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
        }
    ),
    "typescript": frozenset(
        {
            "abstract_method_signature",
            "arrow_function",
            "function_declaration",
            "function_expression",
            "function_signature",
            "function_type",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
            "method_signature",
        }
    ),
    "tsx": frozenset(
        {
            "abstract_method_signature",
            "arrow_function",
            "function_declaration",
            "function_expression",
            "function_signature",
            "function_type",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
            "method_signature",
        }
    ),
}

_G0_FUNCTION_TYPES: dict[LanguageName, frozenset[str]] = {
    "python": frozenset({"function_definition"}),
    "javascript": frozenset(
        {
            "arrow_function",
            "function_declaration",
            "function_expression",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
        }
    ),
    "typescript": frozenset(
        {
            "arrow_function",
            "function_declaration",
            "function_expression",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
        }
    ),
    "tsx": frozenset(
        {
            "arrow_function",
            "function_declaration",
            "function_expression",
            "generator_function",
            "generator_function_declaration",
            "method_definition",
        }
    ),
}

_BLOCK_TYPES = frozenset({"block", "statement_block"})
_PYTHON_CONTROL_FLOW_TYPES = frozenset(
    {
        "for_statement",
        "if_statement",
        "match_statement",
        "try_statement",
        "while_statement",
    }
)
_PYTHON_DECISION_TYPES = frozenset(
    {
        "conditional_expression",
        "elif_clause",
        "except_clause",
        "for_in_clause",
        "for_statement",
        "if_clause",
        "if_statement",
        "while_statement",
    }
)
_JS_CONTROL_FLOW_TYPES = frozenset(
    {
        "do_statement",
        "for_in_statement",
        "for_statement",
        "if_statement",
        "switch_statement",
        "try_statement",
        "while_statement",
    }
)
_JS_DECISION_TYPES = frozenset(
    {
        "catch_clause",
        "do_statement",
        "for_in_statement",
        "for_statement",
        "if_statement",
        "switch_case",
        "ternary_expression",
        "while_statement",
    }
)
_JS_LOGICAL_DECISIONS = frozenset({"&&", "||", "??", "&&=", "||=", "??="})
_JS_DELIMITERS = frozenset({"(", ")", "[", "]", "{", "}", ",", ";", ":"})
_JS_IDENTIFIER_TYPES = frozenset(
    {
        "identifier",
        "private_property_identifier",
        "property_identifier",
        "shorthand_property_identifier",
        "shorthand_property_identifier_pattern",
        "type_identifier",
    }
)
_JS_LITERAL_TYPES = frozenset({"false", "null", "number", "regex", "string", "true"})
_JSX_TAG_TYPES = frozenset(
    {
        "jsx_attribute",
        "jsx_closing_element",
        "jsx_opening_element",
        "jsx_self_closing_element",
    }
)
_TS_TYPE_ONLY_TYPES = frozenset(
    {
        "abstract_method_signature",
        "ambient_declaration",
        "call_signature",
        "construct_signature",
        "function_signature",
        "interface_body",
        "interface_declaration",
        "implements_clause",
        "method_signature",
        "type_alias_declaration",
        "type_annotation",
        "type_arguments",
        "type_parameters",
    }
)
_PYTHON_OPERATOR_TOKENS = frozenset(
    {
        "!=",
        "%",
        "%=",
        "&",
        "&=",
        "*",
        "**",
        "**=",
        "*=",
        "+",
        "+=",
        "-",
        "->",
        "-=",
        ".",
        "/",
        "//",
        "//=",
        "/=",
        ":=",
        "<",
        "<<",
        "<<=",
        "<=",
        "=",
        "==",
        ">",
        ">=",
        ">>",
        ">>=",
        "@",
        "@=",
        "^",
        "^=",
        "|",
        "|=",
        "~",
    }
)
_PYTHON_KEYWORD_OPERATORS = frozenset(keyword.kwlist + keyword.softkwlist) - {
    "False",
    "None",
    "True",
}
_PYTHON_LITERAL_TYPES = frozenset(
    {"ellipsis", "false", "float", "integer", "none", "string", "true"}
)
_DOCSTRING_CONTAINER_TYPES = frozenset({"block", "module"})


@dataclass(frozen=True, slots=True)
class LineTypeCounts:
    """Per-file or per-unit physical line classifications; these are in-memory only."""

    code_only: int
    comment_only: int
    blank: int
    code_and_comment: int

    def as_g0_dict(self) -> dict[str, int]:
        return {
            "lOCode": self.code_only,
            "lOComment": self.comment_only,
            "lOBlank": self.blank,
            "locCodeAndComment": self.code_and_comment,
        }


@dataclass(frozen=True, slots=True)
class JM1FeatureVector:
    """The twelve retained JM1 features, in feature_schema.json order."""

    loc: int
    v_g: int
    uniq_op: int
    uniq_opnd: int
    total_op: int
    total_opnd: int
    n: int
    v: float
    level: float
    d: float
    i: float
    b: float

    def as_g0_dict(self) -> dict[str, int | float]:
        return {
            "loc": self.loc,
            "v(g)": self.v_g,
            "uniq_Op": self.uniq_op,
            "uniq_Opnd": self.uniq_opnd,
            "total_Op": self.total_op,
            "total_Opnd": self.total_opnd,
            "n": self.n,
            "v": self.v,
            "l": self.level,
            "d": self.d,
            "i": self.i,
            "b": self.b,
        }


@dataclass(frozen=True, slots=True)
class DefinitionMetrics:
    """Metrics for one concrete definition.

    ``loc`` is the total physical lines in the unit span, including the
    signature.
    """

    name: str | None
    start_line: int
    end_line: int
    loc: int
    complexity: int


@dataclass(frozen=True, slots=True)
class PredictionUnitMetrics:
    """In-memory JM1 values for one G0 function/method or module-level unit."""

    name: str
    kind: Literal["function", "method", "module"]
    start_line: int
    end_line: int
    features: JM1FeatureVector
    line_types: LineTypeCounts


@dataclass(frozen=True, slots=True)
class FileMetrics:
    """Per-file numeric metrics; line-type counts are not persisted."""

    loc: int
    line_types: LineTypeCounts
    functions: int
    classes: int
    imports: int
    complexity: int | None


@dataclass(frozen=True, slots=True)
class MetricsResult:
    """Metrics for one file, with parse errors reported for every result."""

    parse_error_count: int
    usable: bool
    file_metrics: FileMetrics | None
    definitions: tuple[DefinitionMetrics, ...]
    units: tuple[PredictionUnitMetrics, ...]


@dataclass(frozen=True, slots=True)
class _FunctionNode:
    node: Node
    parent_index: int | None
    body_is_block: bool
    parent: Node | None


def extract_metrics(source: bytes, file_name: str | Path) -> MetricsResult:
    """Extract metrics from bytes, omitting all metrics for an unusable parse."""
    parsed = parse_source(source, file_name)
    parse_error_count = parsed.error_count + parsed.missing_count
    if not parsed.usable:
        return MetricsResult(
            parse_error_count=parse_error_count,
            usable=False,
            file_metrics=None,
            definitions=(),
            units=(),
        )
    return _metrics_from_parse(source, parsed, parse_error_count)


def _extract_metrics_ungated(source: bytes, file_name: str | Path) -> MetricsResult:
    """Extract even when parsing is unusable, for the S5b G0 compatibility adapter."""
    parsed = parse_source(source, file_name)
    return _metrics_from_parse(
        source, parsed, parsed.error_count + parsed.missing_count
    )


def _metrics_from_parse(
    source: bytes, parsed: ParseResult, parse_error_count: int
) -> MetricsResult:
    language = _language_name(parsed.language)
    source_lines = source.decode("utf-8", errors="replace").splitlines()
    docstrings = _docstring_ranges(parsed.tree.root_node)
    function_nodes = _collect_function_nodes(parsed.tree.root_node, language)
    definitions = tuple(
        sorted(
            (
                DefinitionMetrics(
                    name=_definition_name(item.node, item.parent, language),
                    start_line=item.node.start_point.row + 1,
                    end_line=item.node.end_point.row + 1,
                    loc=_line_span(
                        item.node.start_point.row + 1,
                        item.node.end_point.row + 1,
                    ),
                    complexity=1 + _decision_count(item.node, language),
                )
                for item in function_nodes
                if item.body_is_block
            ),
            key=lambda item: item.start_line,
        )
    )
    complexity = max((item.complexity for item in definitions), default=None)
    file_metrics = FileMetrics(
        loc=len(source_lines),
        line_types=_line_types(
            parsed.tree.root_node,
            source_lines,
            docstrings,
            active_lines=frozenset(range(1, len(source_lines) + 1)),
        ),
        functions=len(definitions),
        classes=len(parsed.facts.classes),
        imports=len(parsed.facts.imports),
        complexity=complexity,
    )
    units = _prediction_units(
        source,
        source_lines,
        parsed.tree.root_node,
        language,
        function_nodes,
        docstrings,
        len(source_lines),
    )
    return MetricsResult(
        parse_error_count=parse_error_count,
        usable=parse_error_count <= 1,
        file_metrics=file_metrics,
        definitions=definitions,
        units=units,
    )


def _collect_function_nodes(
    root: Node, language: LanguageName
) -> tuple[_FunctionNode, ...]:
    records: list[_FunctionNode] = []
    pending: list[tuple[Node, int | None, Node | None]] = [(root, None, None)]
    while pending:
        node, parent_index, immediate_parent = pending.pop()
        is_function = node.type in _FUNCTION_TYPES[language]
        body = node.child_by_field_name("body") if is_function else None
        body_is_block = body is not None and body.type in _BLOCK_TYPES
        current_index = parent_index
        if is_function:
            is_g0_unit = body_is_block and node.type in _G0_FUNCTION_TYPES[language]
            if is_g0_unit:
                current_index = len(records)
            records.append(
                _FunctionNode(
                    node=node,
                    parent_index=parent_index,
                    body_is_block=body_is_block,
                    parent=immediate_parent,
                )
            )
        for child in reversed(node.children):
            pending.append((child, current_index, node))
    return tuple(records)


def _definition_name(
    node: Node, parent: Node | None, language: LanguageName
) -> str | None:
    name_node = node.child_by_field_name("name")
    if name_node is None and language != "python" and parent is not None:
        if parent.type == "variable_declarator":
            name_node = parent.child_by_field_name("name")
    if name_node is None or name_node.text is None:
        return None
    return name_node.text.decode("utf-8", errors="replace")


def _prediction_units(
    source: bytes,
    source_lines: list[str],
    root: Node,
    language: LanguageName,
    function_nodes: tuple[_FunctionNode, ...],
    docstrings: frozenset[SourceRange],
    physical_line_count: int,
) -> tuple[PredictionUnitMetrics, ...]:
    g0_functions = tuple(
        item
        for item in function_nodes
        if item.parent_index is None
        and item.body_is_block
        and item.node.type in _G0_FUNCTION_TYPES[language]
    )
    units = [
        _function_unit(source, source_lines, item, language, docstrings)
        for item in g0_functions
    ]
    if language == "python":
        excluded_nodes = tuple(
            node
            for node in _walk_nodes(root)
            if node.type in {"decorator", "function_definition"}
        )
        qualifies = _python_module_qualifies(root)
    else:
        excluded_nodes = tuple(item.node for item in g0_functions)
        qualifies = _javascript_module_qualifies(root, language)
    if qualifies:
        units.append(
            _module_unit(
                source,
                source_lines,
                root,
                language,
                docstrings,
                excluded_nodes,
                physical_line_count,
            )
        )
    return tuple(units)


def _function_unit(
    source: bytes,
    source_lines: list[str],
    function: _FunctionNode,
    language: LanguageName,
    docstrings: frozenset[SourceRange],
) -> PredictionUnitMetrics:
    node = function.node
    name = _definition_name(node, function.parent, language)
    display_name = name if name is not None else "<anonymous>"
    start_line = node.start_point.row + 1
    end_line = node.end_point.row + 1
    unit_loc = _line_span(start_line, end_line)
    line_types = _line_types(
        node,
        source_lines,
        docstrings,
        active_lines=frozenset(range(start_line, end_line + 1)),
    )
    vector = _feature_vector(
        source,
        node,
        language,
        docstrings,
        (),
        unit_loc,
        function.parent
        if node.type == "arrow_function"
        and node.child_by_field_name("name") is None
        and function.parent is not None
        and function.parent.type == "variable_declarator"
        else None,
    )
    kind: Literal["function", "method", "module"] = (
        "method" if node.type == "method_definition" else "function"
    )
    return PredictionUnitMetrics(
        name=display_name,
        kind=kind,
        start_line=start_line,
        end_line=end_line,
        features=vector,
        line_types=line_types,
    )


def _module_unit(
    source: bytes,
    source_lines: list[str],
    root: Node,
    language: LanguageName,
    docstrings: frozenset[SourceRange],
    excluded_nodes: tuple[Node, ...],
    physical_line_count: int,
) -> PredictionUnitMetrics:
    ranges = frozenset((node.start_byte, node.end_byte) for node in excluded_nodes)
    excluded_lines = frozenset(
        line
        for node in excluded_nodes
        for line in range(node.start_point.row + 1, node.end_point.row + 2)
    )
    active_lines = frozenset(
        set(range(1, physical_line_count + 1)) - set(excluded_lines)
    )
    line_types = _line_types(
        root,
        source_lines,
        docstrings,
        active_lines=active_lines,
        excluded_ranges=ranges,
    )
    vector = _feature_vector(
        source,
        root,
        language,
        docstrings,
        ranges,
        len(active_lines),
        None,
    )
    return PredictionUnitMetrics(
        name="<module>",
        kind="module",
        start_line=1,
        end_line=physical_line_count,
        features=vector,
        line_types=line_types,
    )


def _feature_vector(
    source: bytes,
    root: Node,
    language: LanguageName,
    docstrings: frozenset[SourceRange],
    excluded_ranges: Iterable[SourceRange],
    loc: int,
    external_parent: Node | None,
) -> JM1FeatureVector:
    excluded = frozenset(excluded_ranges)
    operators, operands, total_op, total_opnd = _operator_operand_counts(
        root, source, language, docstrings, excluded
    )
    if external_parent is not None and external_parent.type == "variable_declarator":
        binding = external_parent.child_by_field_name("name")
        if binding is not None and binding.type in _JS_IDENTIFIER_TYPES:
            operands.add(binding.text.decode("utf-8", errors="replace"))
            total_opnd += 1
    complexity = 1 + _decision_count(root, language, excluded)
    vocabulary = len(operators) + len(operands)
    length = total_op + total_opnd
    volume = length * log2(vocabulary) if vocabulary else 0.0
    if not operands:
        difficulty = level = intelligence = 0.0
    else:
        difficulty = (len(operators) / 2) * (total_opnd / len(operands))
        level = 1 / difficulty if difficulty else 0.0
        intelligence = volume / difficulty if difficulty else 0.0
    return JM1FeatureVector(
        loc=loc,
        v_g=complexity,
        uniq_op=len(operators),
        uniq_opnd=len(operands),
        total_op=total_op,
        total_opnd=total_opnd,
        n=length,
        v=volume,
        level=level,
        d=difficulty,
        i=intelligence,
        b=volume / 3000,
    )


def _operator_operand_counts(
    root: Node,
    source: bytes,
    language: LanguageName,
    docstrings: frozenset[SourceRange],
    excluded_ranges: frozenset[SourceRange],
) -> tuple[set[str], set[str], int, int]:
    operators: set[str] = set()
    operands: set[str] = set()
    total_op = 0
    total_opnd = 0
    pending: list[tuple[Node, str]] = [(root, "")]
    while pending:
        node, parent_type = pending.pop()
        key = (node.start_byte, node.end_byte)
        if (
            key in excluded_ranges
            or key in docstrings
            or node.type in {"comment", "decorator"}
        ):
            continue
        text = source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
        if language != "python":
            if node.type in _TS_TYPE_ONLY_TYPES or node.type == "jsx_text":
                continue
            if node.type in {"as_expression", "satisfies_expression"}:
                children = node.named_children[:1]
                pending.extend((child, node.type) for child in reversed(children))
                continue
            if node.type == "non_null_expression":
                pending.extend(
                    (child, node.type) for child in reversed(node.named_children)
                )
                continue
            if node.type == "template_string":
                operands.add(text)
                total_opnd += 1
                substitutions = tuple(
                    child
                    for child in node.named_children
                    if child.type == "template_substitution"
                )
                pending.extend((child, node.type) for child in reversed(substitutions))
                continue
            if node.type in _JS_IDENTIFIER_TYPES or node.type in _JS_LITERAL_TYPES:
                operands.add(text)
                total_opnd += 1
                continue
            if node.type == "optional_chain":
                operators.add("?.")
                total_op += 1
                continue
            if (
                not node.is_named
                and node.child_count == 0
                and text not in _JS_DELIMITERS
                and not (parent_type in _JSX_TAG_TYPES and text in {"<", ">", "/", "="})
                and not (parent_type == "optional_parameter" and text == "?")
            ):
                operators.add(text)
                total_op += 1
            pending.extend((child, node.type) for child in reversed(node.children))
            continue
        if node.type in _PYTHON_LITERAL_TYPES or node.type == "identifier":
            operands.add(text)
            total_opnd += 1
            continue
        if not node.is_named and (
            node.type in _PYTHON_OPERATOR_TOKENS
            or text in _PYTHON_OPERATOR_TOKENS
            or text in _PYTHON_KEYWORD_OPERATORS
        ):
            operators.add(text)
            total_op += 1
        pending.extend((child, node.type) for child in reversed(node.children))
    return operators, operands, total_op, total_opnd


def _decision_count(
    root: Node,
    language: LanguageName,
    excluded_ranges: frozenset[SourceRange] = frozenset(),
) -> int:
    decisions = 0
    pending = [root]
    while pending:
        node = pending.pop()
        if (node.start_byte, node.end_byte) in excluded_ranges:
            continue
        if language == "python":
            if node.type in _PYTHON_DECISION_TYPES:
                decisions += 1
            elif node.type == "case_clause" and not _is_default_match_case(node):
                decisions += 1
            elif node.type in {"and", "or"}:
                decisions += 1
        elif node.type in _JS_DECISION_TYPES:
            decisions += 1
        elif node.type in {"binary_expression", "augmented_assignment_expression"}:
            decisions += sum(
                child.type in _JS_LOGICAL_DECISIONS for child in node.children
            )
        pending.extend(reversed(node.children))
    return decisions


def _is_default_match_case(node: Node) -> bool:
    if any(child.type == "if_clause" for child in node.named_children):
        return False
    pattern = next(
        (child for child in node.named_children if child.type == "case_pattern"),
        None,
    )
    return (
        pattern is not None
        and len(pattern.children) == 1
        and pattern.children[0].type == "_"
    )


def _python_module_qualifies(root: Node) -> bool:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in {"decorator", "function_definition"}:
            continue
        if node.type in _PYTHON_CONTROL_FLOW_TYPES or node.type == "call":
            return True
        pending.extend(reversed(node.children))
    return False


def _javascript_module_qualifies(root: Node, language: LanguageName) -> bool:
    excluded = {"decorator", "export_statement", "import_statement"}
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in excluded:
            continue
        if node.type in _G0_FUNCTION_TYPES[language]:
            body = node.child_by_field_name("body")
            if body is not None and body.type == "statement_block":
                continue
        if node.type in _JS_CONTROL_FLOW_TYPES or node.type == "call_expression":
            return True
        pending.extend(reversed(node.children))
    return False


def _docstring_ranges(root: Node) -> frozenset[SourceRange]:
    ranges: set[SourceRange] = set()
    for node in _walk_nodes(root):
        if node.type not in _DOCSTRING_CONTAINER_TYPES:
            continue
        statements = [child for child in node.named_children if child.type != "comment"]
        if not statements or statements[0].type != "expression_statement":
            continue
        literal = next(
            (child for child in statements[0].named_children if child.type == "string"),
            None,
        )
        if literal is not None:
            ranges.add((literal.start_byte, literal.end_byte))
    return frozenset(ranges)


def _walk_nodes(root: Node) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed(node.children))


def _line_types(
    root: Node,
    source_lines: list[str],
    docstrings: frozenset[SourceRange],
    *,
    active_lines: frozenset[int],
    excluded_ranges: frozenset[SourceRange] = frozenset(),
) -> LineTypeCounts:
    code_lines: set[int] = set()
    comment_lines: set[int] = set()
    pending = [root]
    while pending:
        node = pending.pop()
        key = (node.start_byte, node.end_byte)
        if key in excluded_ranges:
            continue
        if node.type == "comment":
            comment_lines.update(_node_line_range(node))
            continue
        if key in docstrings:
            comment_lines.update(_node_line_range(node))
            continue
        if node.child_count == 0:
            code_lines.update(_node_line_range(node))
            continue
        pending.extend(reversed(node.children))

    code_only = comment_only = blank = code_and_comment = 0
    for number in active_lines:
        if number < 1 or number > len(source_lines):
            continue
        has_code = number in code_lines
        has_comment = number in comment_lines
        if has_code and has_comment:
            code_and_comment += 1
        elif has_code:
            code_only += 1
        elif has_comment:
            comment_only += 1
        elif not source_lines[number - 1].strip():
            blank += 1
    return LineTypeCounts(
        code_only=code_only,
        comment_only=comment_only,
        blank=blank,
        code_and_comment=code_and_comment,
    )


def _node_line_range(node: Node) -> range:
    return range(node.start_point.row + 1, node.end_point.row + 2)


def _line_span(start_line: int, end_line: int) -> int:
    return max(0, end_line - start_line + 1)


def _language_name(language: str) -> LanguageName:
    if language == "python":
        return "python"
    if language == "javascript":
        return "javascript"
    if language == "typescript":
        return "typescript"
    if language == "tsx":
        return "tsx"
    raise ValueError("Unsupported language in parse result.")
