"""Detect obvious literal secrets; values shorter than eight characters are skipped.

Known false negatives include parenthesized values, TypeScript ``as const``
values, template strings without substitutions, escape forms rejected by
``ast.literal_eval``, JSX attributes, and secret values containing whitespace.
"""

from __future__ import annotations

import re

from tree_sitter import Node

from app.analyzer.parser import ParseResult
from app.security._syntax import (
    field,
    final_name,
    iter_nodes,
    plain_string_value,
)
from app.security.types import FileKind, SecurityFinding, _LocatedFinding

_SENSITIVE_ENDINGS = frozenset(
    {
        "secret",
        "token",
        "password",
        "passwd",
        "apikey",
        "secretkey",
        "privatekey",
        "accesskey",
    }
)
_KEY_PREFIXES = frozenset(
    {
        "api",
        "secret",
        "private",
        "access",
        "auth",
        "encryption",
        "signing",
        "master",
        "license",
        "aws",
    }
)
_PLACEHOLDERS = frozenset(
    {
        "changeme",
        "change_me",
        "change-me",
        "placeholder",
        "replace_me",
        "replace-me",
        "your_key",
        "your_api_key",
        "your_secret",
        "your_token",
        "your_password",
        "example",
        "sample",
        "dummy",
        "fake",
        "test",
        "none",
        "null",
        "undefined",
        "...",
    }
)
_FORMAT_PLACEHOLDER = re.compile(
    r"(?:%(?:\([^)]+\))?[#0\- +]?\d*(?:\.\d+)?[diouxXeEfFgGcrsa])+"
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_ACRONYM_BOUNDARY = re.compile(r"(?<=[A-Z])(?=[A-Z][a-z])")
_WORD_SEPARATOR = re.compile(r"[^A-Za-z0-9]+")
_MASK_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]")


def _name_words(name: str) -> tuple[str, ...]:
    separated = _ACRONYM_BOUNDARY.sub(" ", _CAMEL_BOUNDARY.sub(" ", name))
    words = _WORD_SEPARATOR.split(separated)
    return tuple(word.casefold() for word in words if word)


def _is_secret_name(name: str) -> bool:
    words = _name_words(name)
    if not words:
        return False
    if words[-1] in _SENSITIVE_ENDINGS:
        return True
    return words[-1] == "key" and len(words) > 1 and words[-2] in _KEY_PREFIXES


def _normalized(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _is_placeholder(value: str, name: str) -> bool:
    trimmed = value.strip()
    lowered = trimmed.casefold()
    if len(trimmed) < 8 or any(character.isspace() for character in trimmed):
        return True
    if lowered.startswith(("http://", "https://")):
        return True
    if len(trimmed) >= 3 and len(set(trimmed)) == 1:
        return True
    if lowered in _PLACEHOLDERS:
        return True
    if lowered.startswith(("your_", "your-")) or lowered.endswith(("_here", "-here")):
        return True
    if (
        (trimmed.startswith("<") and trimmed.endswith(">"))
        or (trimmed.startswith("{{") and trimmed.endswith("}}"))
        or (trimmed.startswith("${") and trimmed.endswith("}"))
    ):
        return True
    if _FORMAT_PLACEHOLDER.fullmatch(trimmed):
        return True
    return _normalized(trimmed) == _normalized("".join(_name_words(name)))


def _sanitized_name(name: str) -> str:
    sanitized = _MASK_NAME_CHARACTERS.sub("_", name)[:48]
    return sanitized or "secret"


def _finding(
    path: str, line: int, kind: FileKind, name: str, source_position: int
) -> _LocatedFinding:
    safe_name = _sanitized_name(name)
    return _LocatedFinding(
        finding=SecurityFinding(
            type="hardcoded_secret",
            severity="LOW" if kind == "test" else "HIGH",
            path=path,
            line=line,
            message=f"Hardcoded Secret - {safe_name}",
            masked_excerpt=f'{safe_name} = "[REDACTED]"',
        ),
        source_position=source_position,
    )


def _append_if_secret(
    findings: list[_LocatedFinding],
    path: str,
    kind: FileKind,
    name: str | None,
    value_node: Node | None,
    source_position: int,
    line: int,
) -> None:
    if name is None or not _is_secret_name(name):
        return
    value = plain_string_value(value_node)
    if value is None or _is_placeholder(value, name):
        return
    findings.append(_finding(path, line, kind, name, source_position))


def _pair_parent_is_supported(pair: Node, language: str) -> bool:
    parent = pair.parent
    if parent is None:
        return False
    if language == "python":
        return parent.type == "dictionary"
    return parent.type == "object"


def _key_name(node: Node | None) -> str | None:
    if node is not None and node.type == "string":
        return plain_string_value(node)
    return final_name(node)


def detect_secrets(
    parsed: ParseResult, path: str, kind: FileKind, comment_types: frozenset[str]
) -> tuple[_LocatedFinding, ...]:
    findings: list[_LocatedFinding] = []
    language = parsed.language
    for node in iter_nodes(parsed.tree.root_node, comment_types):
        name: str | None = None
        value_node: Node | None = None
        if language == "python" and node.type == "assignment":
            name = final_name(field(node, "left"))
            value_node = field(node, "right")
        elif language in {"javascript", "typescript", "tsx"}:
            if node.type == "variable_declarator":
                name = final_name(field(node, "name"))
                value_node = field(node, "value")
            elif node.type == "assignment_expression":
                name = final_name(field(node, "left"))
                value_node = field(node, "right")
            elif node.type in {"field_definition", "public_field_definition"}:
                field_name = field(node, "property")
                if field_name is None:
                    field_name = field(node, "name")
                name = final_name(field_name)
                value_node = field(node, "value")
        if name is not None or value_node is not None:
            _append_if_secret(
                findings,
                path,
                kind,
                name,
                value_node,
                node.start_byte,
                node.start_point.row + 1,
            )
        elif language == "python" and node.type == "keyword_argument":
            name = final_name(field(node, "name"))
            _append_if_secret(
                findings,
                path,
                kind,
                name,
                field(node, "value"),
                node.start_byte,
                node.start_point.row + 1,
            )
        elif node.type == "pair" and _pair_parent_is_supported(node, language):
            name = _key_name(field(node, "key"))
            _append_if_secret(
                findings,
                path,
                kind,
                name,
                field(node, "value"),
                node.start_byte,
                node.start_point.row + 1,
            )
    return tuple(findings)
