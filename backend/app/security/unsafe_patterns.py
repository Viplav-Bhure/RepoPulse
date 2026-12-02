"""Detect selected direct unsafe syntax.

Known false negatives include ``window.eval`` and other aliased or member forms;
aliases and dataflow are not resolved.
"""

from __future__ import annotations

from tree_sitter import Node

from app.analyzer.parser import ParseResult
from app.security._syntax import (
    field,
    has_descendant_type,
    iter_nodes,
    named_children,
    plain_string_value,
    text,
    unwrap_parentheses,
)
from app.security.types import SecurityFinding, _LocatedFinding

_SUBPROCESS_FUNCTIONS = frozenset(
    {"run", "Popen", "call", "check_call", "check_output"}
)
_SAFE_YAML_LOADERS = frozenset({"SafeLoader", "CSafeLoader"})


def _located(path: str, node: Node, message: str) -> _LocatedFinding:
    return _LocatedFinding(
        finding=SecurityFinding(
            type="unsafe_function_usage",
            severity="MEDIUM",
            path=path,
            line=node.start_point.row + 1,
            message=message,
            masked_excerpt=None,
        ),
        source_position=node.start_byte,
    )


def _is_identifier(node: Node | None, expected: str) -> bool:
    return node is not None and node.type == "identifier" and text(node) == expected


def _attribute_parts(node: Node | None) -> tuple[Node | None, str | None]:
    if node is None or node.type != "attribute":
        return None, None
    return field(node, "object"), text(field(node, "attribute"))


def _python_call_name(node: Node) -> tuple[str | None, str | None]:
    function = field(node, "function")
    if function is None:
        return None, None
    if function.type == "identifier":
        return None, text(function)
    owner, attribute = _attribute_parts(function)
    if (
        _is_identifier(owner, "pickle")
        or _is_identifier(owner, "subprocess")
        or (_is_identifier(owner, "yaml"))
    ):
        return text(owner), attribute
    return None, None


def _python_args(node: Node) -> tuple[Node, ...]:
    return named_children(field(node, "arguments"))


def _shell_true(node: Node) -> bool:
    for argument in _python_args(node):
        if argument.type != "keyword_argument":
            continue
        if text(field(argument, "name")) == "shell":
            value = field(argument, "value")
            if value is not None and value.type == "true" and text(value) == "True":
                return True
    return False


def _loader_name(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "identifier":
        return text(node)
    if node.type == "attribute":
        return text(field(node, "attribute"))
    return None


def _yaml_load_is_safe(node: Node) -> bool:
    args = _python_args(node)
    explicit_loaders = [
        field(argument, "value")
        for argument in args
        if argument.type == "keyword_argument"
        and text(field(argument, "name")) == "Loader"
    ]
    positional = [argument for argument in args if argument.type != "keyword_argument"]
    if len(positional) > 1:
        explicit_loaders.append(positional[1])
    return bool(explicit_loaders) and all(
        _loader_name(loader) in _SAFE_YAML_LOADERS for loader in explicit_loaders
    )


def _javascript_call_name(node: Node) -> tuple[str | None, str | None]:
    function = field(node, "function")
    if function is not None and function.type == "identifier":
        return None, text(function)
    if function is None or function.type != "member_expression":
        return None, None
    owner = field(function, "object")
    property_node = field(function, "property")
    return text(owner), text(property_node)


def _member_name(node: Node | None) -> str | None:
    if node is None:
        return None
    if node.type == "member_expression":
        return text(field(node, "property"))
    if node.type == "subscript_expression":
        return plain_string_value(field(node, "index"))
    return None


def _is_literal_inner_html_value(node: Node | None) -> bool:
    node = unwrap_parentheses(node)
    if node is None:
        return False
    if node.type == "string":
        return True
    return node.type == "template_string" and not has_descendant_type(
        node, "template_substitution"
    )


def _js_first_argument(node: Node) -> Node | None:
    arguments = field(node, "arguments")
    return next(iter(named_children(arguments)), None)


def _is_dynamic_exec_argument(node: Node) -> bool:
    node = unwrap_parentheses(node)
    if node is None:
        return False
    if node.type == "binary_expression":
        return text(field(node, "operator")) == "+"
    return node.type == "template_string" and has_descendant_type(
        node, "template_substitution"
    )


def _javascript_unsafe(node: Node, path: str) -> tuple[_LocatedFinding, ...]:
    findings: list[_LocatedFinding] = []
    node_type = node.type
    if node_type == "call_expression":
        owner, function = _javascript_call_name(node)
        if owner is None and function == "eval":
            findings.append(_located(path, node, "Unsafe Function Usage - eval"))
        elif owner == "child_process" and function == "exec":
            argument = _js_first_argument(node)
            if argument is not None and _is_dynamic_exec_argument(argument):
                findings.append(
                    _located(
                        path,
                        node,
                        "Unsafe Function Usage - child_process.exec",
                    )
                )
    elif node_type == "new_expression" and _is_identifier(
        field(node, "constructor"), "Function"
    ):
        findings.append(
            _located(path, node, "Unsafe Function Usage - Function constructor")
        )
    elif node_type in {
        "assignment_expression",
        "augmented_assignment_expression",
    }:
        left = field(node, "left")
        if _member_name(left) == "innerHTML" and not _is_literal_inner_html_value(
            field(node, "right")
        ):
            findings.append(_located(path, node, "Unsafe Function Usage - innerHTML"))
    elif node_type == "jsx_attribute":
        if any(
            child.type == "property_identifier"
            and text(child) == "dangerouslySetInnerHTML"
            for child in node.children
        ):
            findings.append(
                _located(
                    path,
                    node,
                    "Unsafe Function Usage - dangerouslySetInnerHTML",
                )
            )
    elif node_type == "pair":
        key = field(node, "key")
        key_name = (
            text(key) if key is not None and key.type == "property_identifier" else None
        )
        if key is not None and key.type == "string":
            key_name = plain_string_value(key)
        if key_name == "dangerouslySetInnerHTML":
            findings.append(
                _located(
                    path,
                    node,
                    "Unsafe Function Usage - dangerouslySetInnerHTML",
                )
            )
    return tuple(findings)


def _python_unsafe(node: Node, path: str) -> tuple[_LocatedFinding, ...]:
    if node.type != "call":
        return ()
    owner, function = _python_call_name(node)
    if owner is None and function in {"eval", "exec"}:
        return (_located(path, node, f"Unsafe Function Usage - {function}"),)
    if owner == "pickle" and function in {"load", "loads"}:
        return (_located(path, node, f"Unsafe Function Usage - pickle.{function}"),)
    if (
        owner == "subprocess"
        and function in _SUBPROCESS_FUNCTIONS
        and _shell_true(node)
    ):
        return (
            _located(
                path,
                node,
                f"Unsafe Function Usage - subprocess.{function}(shell=True)",
            ),
        )
    if owner == "yaml" and function == "load" and not _yaml_load_is_safe(node):
        return (_located(path, node, "Unsafe Function Usage - yaml.load"),)
    return ()


def detect_unsafe_patterns(
    parsed: ParseResult, path: str, comment_types: frozenset[str]
) -> tuple[_LocatedFinding, ...]:
    findings: list[_LocatedFinding] = []
    for node in iter_nodes(parsed.tree.root_node, comment_types):
        if parsed.language == "python":
            findings.extend(_python_unsafe(node, path))
        elif parsed.language in {"javascript", "typescript", "tsx"}:
            findings.extend(_javascript_unsafe(node, path))
    return tuple(findings)
