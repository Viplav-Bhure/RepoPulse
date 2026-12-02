"""Iterative Tree-sitter helpers shared by the pure security detectors."""

from __future__ import annotations

import ast
from collections.abc import Iterator

from tree_sitter import Language, Node

from app.analyzer.parser import ParseResult

_REQUIRED_NODES = {
    "python": frozenset(
        {
            "assignment",
            "attribute",
            "subscript",
            "string",
            "interpolation",
            "concatenated_string",
            "pair",
            "dictionary",
            "keyword_argument",
            "call",
            "argument_list",
            "identifier",
        }
    ),
    "javascript": frozenset(
        {
            "variable_declarator",
            "assignment_expression",
            "augmented_assignment_expression",
            "member_expression",
            "subscript_expression",
            "string",
            "template_string",
            "template_substitution",
            "parenthesized_expression",
            "binary_expression",
            "call_expression",
            "arguments",
            "new_expression",
            "pair",
            "object",
            "field_definition",
            "property_identifier",
            "identifier",
        }
    ),
    "typescript": frozenset(
        {
            "variable_declarator",
            "assignment_expression",
            "augmented_assignment_expression",
            "member_expression",
            "subscript_expression",
            "string",
            "template_string",
            "template_substitution",
            "parenthesized_expression",
            "binary_expression",
            "call_expression",
            "arguments",
            "new_expression",
            "pair",
            "object",
            "public_field_definition",
            "property_identifier",
            "identifier",
        }
    ),
    "tsx": frozenset(
        {
            "variable_declarator",
            "assignment_expression",
            "augmented_assignment_expression",
            "member_expression",
            "subscript_expression",
            "string",
            "template_string",
            "template_substitution",
            "parenthesized_expression",
            "binary_expression",
            "call_expression",
            "arguments",
            "new_expression",
            "pair",
            "object",
            "public_field_definition",
            "property_identifier",
            "identifier",
            "jsx_attribute",
        }
    ),
}


def validate_grammar(parsed: ParseResult) -> frozenset[str]:
    language: Language = parsed.tree.language
    named_types = frozenset(
        language.node_kind_for_id(node_id)
        for node_id in range(language.node_kind_count)
        if language.node_kind_is_named(node_id)
    )
    required = _REQUIRED_NODES.get(parsed.language)
    if required is None:
        raise ValueError(f"Unsupported parser language: {parsed.language}")
    missing = required - named_types
    if missing:
        raise RuntimeError(
            "Tree-sitter grammar metadata is missing node kinds: "
            + ", ".join(sorted(missing))
        )
    return frozenset(node_type for node_type in named_types if "comment" in node_type)


def iter_nodes(root: Node, comment_types: frozenset[str]) -> Iterator[Node]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in comment_types:
            continue
        yield node
        pending.extend(reversed(node.children))


def field(node: Node, name: str) -> Node | None:
    return node.child_by_field_name(name)


def text(node: Node | None) -> str | None:
    if node is None or node.text is None:
        return None
    return node.text.decode("utf-8", errors="replace")


def plain_string_value(node: Node | None) -> str | None:
    if node is None or node.type != "string":
        return None
    pending = [node]
    while pending:
        current = pending.pop()
        if current.type in {"interpolation", "template_substitution"}:
            return None
        pending.extend(current.children)
    raw = text(node)
    if raw is None:
        return None
    try:
        value = ast.literal_eval(raw)
    except (SyntaxError, ValueError, UnicodeError):
        return None
    return value if isinstance(value, str) else None


def has_descendant_type(node: Node, node_type: str) -> bool:
    pending = list(reversed(node.children))
    while pending:
        current = pending.pop()
        if current.type == node_type:
            return True
        pending.extend(reversed(current.children))
    return False


def named_children(node: Node | None) -> tuple[Node, ...]:
    if node is None:
        return ()
    return tuple(child for child in node.children if child.is_named)


def unwrap_parentheses(node: Node | None) -> Node | None:
    while node is not None and node.type == "parenthesized_expression":
        children = named_children(node)
        if len(children) != 1:
            return node
        node = children[0]
    return node


def final_name(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type in {"identifier", "property_identifier"}:
        return text(node)
    if node.type == "attribute":
        return text(field(node, "attribute"))
    if node.type == "member_expression":
        return text(field(node, "property"))
    if node.type == "subscript":
        return plain_string_value(field(node, "subscript"))
    if node.type == "subscript_expression":
        return plain_string_value(field(node, "index"))
    return None
