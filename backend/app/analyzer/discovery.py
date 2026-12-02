"""Bounded repository file discovery and source/test classification."""

from __future__ import annotations

import fnmatch
import os
import stat
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from app.github.clone import (
    MAX_TREE_DEPTH,
    MAX_TREE_ENTRIES,
    SUPPORTED_EXTENSIONS,
    CloneAnalysisError,
    RepositoryTooLargeError,
    is_link_or_reparse,
)
from app.github.workspace import SourceReadError

Language = Literal["python", "javascript", "typescript"]
FileKind = Literal["source", "test"]
WarningCode = Literal[
    "path_too_long",
    "unsafe_path",
    "file_too_large",
    "binary_file",
    "minified_file",
    "unreadable_file",
    "unsupported_files",
]
SourceReader = Callable[[Path | str, str, int], bytes]

MAX_DISCOVERY_PATH_LENGTH = 1024
MINIFIED_MIN_SIZE_BYTES = 5120
MINIFIED_AVERAGE_LINE_LENGTH_BYTES = 300

IGNORED_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        "dist",
        "build",
        ".next",
        "__pycache__",
        "venv",
        ".venv",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".nuxt",
        ".turbo",
        ".cache",
        "coverage",
        "htmlcov",
        "site-packages",
        "bower_components",
    }
)

UNSUPPORTED_EXTENSIONS = frozenset(
    {
        ".go",
        ".java",
        ".kt",
        ".kts",
        ".rb",
        ".rs",
        ".c",
        ".h",
        ".cc",
        ".cpp",
        ".hpp",
        ".cs",
        ".php",
        ".swift",
        ".scala",
        ".dart",
        ".lua",
        ".vue",
        ".svelte",
    }
)

_LANGUAGES: dict[str, Language] = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
}

_WARNING_ORDER: tuple[WarningCode, ...] = (
    "path_too_long",
    "unsafe_path",
    "file_too_large",
    "binary_file",
    "minified_file",
    "unreadable_file",
    "unsupported_files",
)

_WARNING_MESSAGES: dict[WarningCode, str] = {
    "path_too_long": "Skipped {count} path(s) longer than 1024 characters.",
    "unsafe_path": "Skipped {count} unsafe or non-regular path(s).",
    "file_too_large": "Skipped {count} file(s) above the configured size limit.",
    "binary_file": "Skipped {count} binary file(s).",
    "minified_file": "Skipped {count} minified file(s).",
    "unreadable_file": "Skipped {count} unreadable file(s).",
    "unsupported_files": (
        "This repository contains unsupported files. Supported files were analyzed."
    ),
}

_TEST_DIRECTORY_NAMES = frozenset({"test", "tests", "__tests__", "spec", "specs"})


@dataclass(frozen=True, slots=True)
class DiscoveredFile:
    path: str
    language: Language
    kind: FileKind
    size: int


@dataclass(frozen=True, slots=True)
class DiscoveryWarning:
    stage: Literal["discovery"]
    code: WarningCode
    message: str


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    files: tuple[DiscoveredFile, ...]
    unsupported_count: int
    warnings: tuple[DiscoveryWarning, ...]
    skip_counts: dict[WarningCode, int]


def is_excluded(relative_posix_path: Path | str, is_dir: bool = False) -> bool:
    """Return whether a relative path is excluded by its names alone.

    ``is_dir`` is retained for compatibility with callers that know the entry
    type; the existing supported-file counter calls this predicate with one
    argument, so the exclusion rules do not depend on it.
    """
    del is_dir
    path = _as_posix_path(relative_posix_path)
    if any(part in IGNORED_NAMES for part in path.parts):
        return True
    return _is_minified_name(path.name)


def discover_files(
    root: Path | str,
    *,
    max_file_size_bytes: int,
    reader: SourceReader,
    deadline_check: Callable[[], None] | None = None,
) -> DiscoveryResult:
    """Discover readable supported files without retaining source contents."""
    if (
        isinstance(max_file_size_bytes, bool)
        or not isinstance(max_file_size_bytes, int)
        or max_file_size_bytes <= 0
    ):
        raise ValueError("max_file_size_bytes must be a positive integer.")

    root_path = Path(root)
    pending: list[tuple[Path, PurePosixPath, int]] = [(root_path, PurePosixPath(), 0)]
    entries_seen = 0
    unsupported_count = 0
    skip_counts: dict[WarningCode, int] = {}
    discovered: list[DiscoveredFile] = []

    try:
        while pending:
            directory, relative_directory, parent_depth = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    if deadline_check is not None:
                        deadline_check()
                    relative_path = relative_directory / entry.name
                    relative_text = relative_path.as_posix()
                    entry_stat = entry.stat(follow_symlinks=False)

                    depth = parent_depth + 1
                    entries_seen += 1
                    if entries_seen > MAX_TREE_ENTRIES or depth > MAX_TREE_DEPTH:
                        raise RepositoryTooLargeError()

                    if _has_ignored_component(relative_path):
                        continue

                    extension = _extension(entry.name)
                    is_directory = stat.S_ISDIR(entry_stat.st_mode)
                    if stat.S_ISREG(entry_stat.st_mode) and (
                        extension in UNSUPPORTED_EXTENSIONS
                    ):
                        unsupported_count += 1
                        continue

                    if not is_directory and extension not in SUPPORTED_EXTENSIONS:
                        continue

                    path_error = _path_warning(relative_path)
                    if path_error is not None:
                        _record_skip(skip_counts, path_error)
                        continue

                    if is_link_or_reparse(entry_stat):
                        _record_skip(skip_counts, "unsafe_path")
                        continue

                    if is_directory:
                        if is_excluded(relative_path, True):
                            continue
                        pending.append((Path(entry.path), relative_path, depth))
                        continue

                    if not stat.S_ISREG(entry_stat.st_mode):
                        _record_skip(skip_counts, "unsafe_path")
                        continue

                    extension = _extension(entry.name)
                    if extension not in SUPPORTED_EXTENSIONS:
                        continue
                    language = _LANGUAGES.get(extension)
                    if language is None:
                        raise CloneAnalysisError()

                    if entry_stat.st_size > max_file_size_bytes:
                        _record_skip(skip_counts, "file_too_large")
                        continue

                    try:
                        content = reader(root, relative_text, max_file_size_bytes)
                    except SourceReadError as error:
                        _record_skip(skip_counts, _warning_for_read_error(error))
                        continue

                    if b"\x00" in content[:8192]:
                        _record_skip(skip_counts, "binary_file")
                        continue

                    if _is_minified_name(entry.name) or _has_long_average_line(content):
                        _record_skip(skip_counts, "minified_file")
                        continue

                    discovered.append(
                        DiscoveredFile(
                            path=relative_text,
                            language=language,
                            kind=_file_kind(relative_path),
                            size=len(content),
                        )
                    )
                    if deadline_check is not None:
                        deadline_check()
    except RepositoryTooLargeError:
        raise
    except (OSError, ValueError):
        raise CloneAnalysisError() from None

    if unsupported_count:
        skip_counts["unsupported_files"] = unsupported_count

    warnings = tuple(
        DiscoveryWarning(
            stage="discovery",
            code=code,
            message=(
                _WARNING_MESSAGES[code]
                if code == "unsupported_files"
                else _WARNING_MESSAGES[code].format(count=skip_counts[code])
            ),
        )
        for code in _WARNING_ORDER
        if skip_counts.get(code, 0)
    )
    return DiscoveryResult(
        files=tuple(sorted(discovered, key=lambda item: item.path)),
        unsupported_count=unsupported_count,
        warnings=warnings,
        skip_counts=skip_counts,
    )


def _as_posix_path(path: Path | str) -> PurePosixPath:
    if isinstance(path, Path):
        return PurePosixPath(path.as_posix())
    return PurePosixPath(path)


def _extension(name: str) -> str:
    return Path(name).suffix.lower()


def _has_ignored_component(path: PurePosixPath) -> bool:
    return any(part in IGNORED_NAMES for part in path.parts)


def _is_minified_name(name: str) -> bool:
    return _extension(name) in SUPPORTED_EXTENSIONS and fnmatch.fnmatchcase(
        name.lower(), "*.min.*"
    )


def _path_warning(
    path: PurePosixPath,
) -> Literal["path_too_long", "unsafe_path"] | None:
    relative_text = path.as_posix()
    if len(relative_text) > MAX_DISCOVERY_PATH_LENGTH:
        return "path_too_long"
    try:
        relative_text.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return "unsafe_path"
    if any(
        unicodedata.category(character) == "Cc" for character in relative_text
    ) or any("\\" in part for part in path.parts):
        return "unsafe_path"
    return None


def _warning_for_read_error(error: SourceReadError) -> WarningCode:
    if error.reason == "too_large":
        return "file_too_large"
    if error.reason in {"unsafe_path", "not_regular"}:
        return "unsafe_path"
    if error.reason == "unreadable":
        return "unreadable_file"
    raise ValueError("Unknown source-read error reason.") from error


def _has_long_average_line(content: bytes) -> bool:
    if len(content) <= MINIFIED_MIN_SIZE_BYTES:
        return False
    lines = content.splitlines()
    if not lines:
        return False
    average_line_length = sum(map(len, lines)) / len(lines)
    return average_line_length > MINIFIED_AVERAGE_LINE_LENGTH_BYTES


def _file_kind(path: PurePosixPath) -> FileKind:
    if any(part.lower() in _TEST_DIRECTORY_NAMES for part in path.parts[:-1]):
        return "test"

    filename = path.name.lower()
    if (
        filename.startswith("test_")
        and filename.endswith(".py")
        or filename.endswith("_test.py")
        or filename == "conftest.py"
        or ".test." in filename
        or ".spec." in filename
    ):
        return "test"
    return "source"


def _record_skip(skip_counts: dict[WarningCode, int], code: WarningCode) -> None:
    skip_counts[code] = skip_counts.get(code, 0) + 1
