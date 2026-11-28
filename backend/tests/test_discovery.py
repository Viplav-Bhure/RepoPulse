"""Tests for bounded repository file discovery."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path, PurePosixPath

import pytest

from app.analyzer import discovery
from app.analyzer.discovery import (
    DiscoveryResult,
    discover_files,
    is_excluded,
)
from app.github import clone as clone_module
from app.github.clone import RepositoryTooLargeError, count_supported_files
from app.github.workspace import SourceReadError

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "mixed_langs"


class FakeReader:
    def __init__(self, failures: dict[str, str] | None = None) -> None:
        self.failures = failures or {}
        self.calls: list[str] = []

    def __call__(self, root: Path | str, relative_path: str, max_bytes: int) -> bytes:
        self.calls.append(relative_path)
        reason = self.failures.get(relative_path)
        if reason is not None:
            if reason == "too_large":
                raise SourceReadError("too_large")
            if reason == "unsafe_path":
                raise SourceReadError("unsafe_path")
            if reason == "not_regular":
                raise SourceReadError("not_regular")
            if reason == "unreadable":
                raise SourceReadError("unreadable")
            raise ValueError(f"Unknown fake reader failure: {reason}")

        source_path = Path(root).joinpath(*PurePosixPath(relative_path).parts)
        content = source_path.read_bytes()
        if len(content) > max_bytes:
            raise SourceReadError("too_large")
        return content


def _copy_fixture(destination: Path) -> Path:
    shutil.copytree(FIXTURE_ROOT, destination)
    return destination


def _discover(
    root: Path,
    reader: FakeReader | None = None,
    *,
    max_file_size_bytes: int = 1_048_576,
) -> tuple[DiscoveryResult, FakeReader]:
    selected_reader = reader or FakeReader()
    result = discover_files(
        root,
        max_file_size_bytes=max_file_size_bytes,
        reader=selected_reader,
    )
    return result, selected_reader


def test_discovery_matches_supported_count_and_classifies_mixed_languages(
    tmp_path: Path,
) -> None:
    root = _copy_fixture(tmp_path / "repository")
    (root / "A.PY").write_text("value = 1\n", encoding="utf-8")

    result, reader = _discover(root)

    assert [item.path for item in result.files] == [
        "A.PY",
        "app.py",
        "util.js",
        "widget.tsx",
    ]
    assert {item.path: item.language for item in result.files} == {
        "A.PY": "python",
        "app.py": "python",
        "util.js": "javascript",
        "widget.tsx": "typescript",
    }
    assert all(item.kind == "source" for item in result.files)
    assert count_supported_files(root, is_excluded) == len(result.files)
    assert result.unsupported_count == 1
    assert result.skip_counts == {"unsupported_files": 1}
    assert [
        (warning.stage, warning.code, warning.message) for warning in result.warnings
    ] == [
        (
            "discovery",
            "unsupported_files",
            (
                "This repository contains unsupported files. "
                "Supported files were analyzed."
            ),
        )
    ]
    assert set(reader.calls) == {"A.PY", "app.py", "util.js", "widget.tsx"}


def test_test_file_classification_is_case_insensitive(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    (root / "Tests").mkdir(parents=True)
    (root / "src").mkdir()
    paths = (
        "Tests/example.py",
        "src/TEST_helper.PY",
        "src/fixture_TEST.PY",
        "src/CONFTEST.PY",
        "src/widget.TEST.tsx",
        "src/widget.SPEC.js",
        "src/application.py",
    )
    for relative_path in paths:
        target = root / Path(*PurePosixPath(relative_path).parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"content\n")

    result, _ = _discover(root)

    assert {item.path for item in result.files if item.kind == "test"} == set(paths) - {
        "src/application.py"
    }
    assert (
        next(item for item in result.files if item.path == "src/application.py").kind
        == "source"
    )


def test_ignored_names_are_pruned_at_any_depth_and_case_sensitive(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    ignored_names = (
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
    )
    for name in ignored_names:
        ignored_file = root / "nested" / name / "hidden.py"
        ignored_file.parent.mkdir(parents=True, exist_ok=True)
        ignored_file.write_bytes(b"hidden\n")
    dot_git_file = root / "nested" / "metadata" / ".git"
    dot_git_file.parent.mkdir(parents=True)
    dot_git_file.write_bytes(b"metadata")
    case_root = tmp_path / "case-variant"
    visible = case_root / "Dist" / "visible.py"
    visible.parent.mkdir(parents=True)
    visible.write_bytes(b"visible\n")

    result, _ = _discover(root)
    case_result, _ = _discover(case_root)

    assert result.files == ()
    assert result.skip_counts == {}
    assert [item.path for item in case_result.files] == ["Dist/visible.py"]
    assert result.warnings == ()
    assert is_excluded(Path("nested") / ".git")
    assert is_excluded("nested/node_modules/file.js")
    assert not is_excluded("nested/Dist/visible.py")


def test_minified_name_exclusion_only_applies_to_supported_final_extension(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    minified_directory = root / "folder.min.js"
    minified_directory.mkdir(parents=True)
    (minified_directory / "hidden.py").write_bytes(b"hidden\n")
    other_directory = root / "folder.min.y"
    other_directory.mkdir()
    (other_directory / "visible.py").write_bytes(b"visible\n")
    (root / "bundle.MIN.PY").write_bytes(b"content\n")
    (root / "unsupported.min.go").write_bytes(b"package main\n")

    result, reader = _discover(root)

    assert [item.path for item in result.files] == ["folder.min.y/visible.py"]
    assert result.unsupported_count == 1
    assert result.skip_counts == {
        "minified_file": 1,
        "unsupported_files": 1,
    }
    assert is_excluded(Path("folder.min.js"), True)
    assert not is_excluded(Path("folder.min.y"), True)
    assert not is_excluded(Path("unsupported.min.go"))
    assert "bundle.MIN.PY" in reader.calls


def test_discovery_applies_first_warning_only_and_emits_fixed_messages(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    too_long = root
    for index in range(6):
        too_long /= f"segment{index}-" + ("x" * 180)
    too_long.mkdir(parents=True)
    (too_long / "hidden.py").write_bytes(b"hidden\n")

    root.mkdir(exist_ok=True)
    (root / "unsafe.py").write_bytes(b"content\n")
    (root / "large.py").write_bytes(b"123456789")
    (root / "binary.py").write_bytes(b"\x00text")
    (root / "bundle.min.js").write_bytes(b"content\n")
    (root / "unreadable.py").write_bytes(b"content\n")
    (root / "main.go").write_bytes(b"package main\n")
    reader = FakeReader({"unsafe.py": "unsafe_path", "unreadable.py": "unreadable"})

    result, reader = _discover(root, reader, max_file_size_bytes=8)

    assert result.files == ()
    assert result.skip_counts == {
        "path_too_long": 1,
        "unsafe_path": 1,
        "file_too_large": 1,
        "binary_file": 1,
        "minified_file": 1,
        "unreadable_file": 1,
        "unsupported_files": 1,
    }
    assert [(warning.code, warning.message) for warning in result.warnings] == [
        ("path_too_long", "Skipped 1 path(s) longer than 1024 characters."),
        ("unsafe_path", "Skipped 1 unsafe or non-regular path(s)."),
        ("file_too_large", "Skipped 1 file(s) above the configured size limit."),
        ("binary_file", "Skipped 1 binary file(s)."),
        ("minified_file", "Skipped 1 minified file(s)."),
        ("unreadable_file", "Skipped 1 unreadable file(s)."),
        (
            "unsupported_files",
            (
                "This repository contains unsupported files. "
                "Supported files were analyzed."
            ),
        ),
    ]
    assert all(warning.stage == "discovery" for warning in result.warnings)
    assert "unsafe.py" in reader.calls
    assert "large.py" not in reader.calls
    assert all(root.as_posix() not in warning.message for warning in result.warnings)


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("too_large", "file_too_large"),
        ("unsafe_path", "unsafe_path"),
        ("not_regular", "unsafe_path"),
        ("unreadable", "unreadable_file"),
    ],
)
def test_reader_errors_map_to_one_skip_code(
    tmp_path: Path, reason: str, code: str
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "source.py").write_bytes(b"source\n")

    result, reader = _discover(root, FakeReader({"source.py": reason}))

    assert len(reader.calls) == 1
    assert result.files == ()
    assert result.skip_counts == {code: 1}
    assert result.warnings[0].code == code


def test_unsupported_files_are_counted_by_extension_without_reads(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    for extension in discovery.UNSUPPORTED_EXTENSIONS:
        (root / f"unsupported{extension}").write_bytes(b"ignored content")
    (root / "UPPER.GO").write_bytes(b"ignored content")
    reader = FakeReader()

    result, reader = _discover(root, reader)

    assert result.unsupported_count == len(discovery.UNSUPPORTED_EXTENSIONS) + 1
    assert result.skip_counts == {
        "unsupported_files": len(discovery.UNSUPPORTED_EXTENSIONS) + 1
    }
    assert reader.calls == []


def test_entries_without_supported_extensions_are_skipped_silently(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "README").write_bytes(b"documentation")
    (root / "image.png").write_bytes(b"image")
    reader = FakeReader()

    result, reader = _discover(root, reader)

    assert result.unsupported_count == 0
    assert result.skip_counts == {}
    assert result.warnings == ()
    assert reader.calls == []


def test_unsupported_files_with_long_or_invalid_names_count_only_as_unsupported(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    long_directory = root
    for index in range(5):
        long_directory /= f"segment{index}-" + ("x" * 180)
    long_directory.mkdir(parents=True)
    long_name = "unsupported-" + ("x" * 150) + ".go"
    (long_directory / long_name).write_bytes(b"package main\n")
    if os.name != "nt":
        (root / "bad\\unsupported.go").write_bytes(b"package main\n")

    result, reader = _discover(root)

    expected_count = 2 if os.name != "nt" else 1
    assert result.unsupported_count == expected_count
    assert result.skip_counts == {"unsupported_files": expected_count}
    assert [warning.code for warning in result.warnings] == ["unsupported_files"]
    assert reader.calls == []


def test_generated_name_patterns_remain_analyzed(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "types.d.ts").write_bytes(b"export type Item = string;\n")
    (root / "generated_pb2.py").write_bytes(b"value = 1\n")

    result, _ = _discover(root)

    assert [item.path for item in result.files] == [
        "generated_pb2.py",
        "types.d.ts",
    ]


def test_minified_average_uses_bytes_splitlines_and_strict_threshold(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "long.js").write_bytes(b"a" * 6000)
    (root / "exact_average.js").write_bytes(b"\n".join([b"a" * 300] * 18))
    (root / "empty.ts").write_bytes(b"")
    reader = FakeReader()

    result, reader = _discover(root, reader)

    assert [item.path for item in result.files] == ["empty.ts", "exact_average.js"]
    assert result.skip_counts == {"minified_file": 1}
    assert set(reader.calls) == {"long.js", "exact_average.js", "empty.ts"}


def test_binary_check_uses_only_first_8192_bytes_and_precedes_minified_name(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "binary.min.js").write_bytes(b"\x00" + b"a" * 6000)
    (root / "late_nul.js").write_bytes(b"a" * 8192 + b"\x00")

    result, reader = _discover(root)

    assert set(reader.calls) == {"binary.min.js", "late_nul.js"}
    assert result.skip_counts == {"binary_file": 1, "minified_file": 1}
    assert [warning.code for warning in result.warnings] == [
        "binary_file",
        "minified_file",
    ]


@pytest.mark.skipif(os.name == "nt", reason="POSIX filenames may contain backslashes")
def test_backslash_names_are_reported_as_unsafe(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "bad\\name.py").write_bytes(b"content\n")

    result, reader = _discover(root)

    assert result.skip_counts == {"unsafe_path": 1}
    assert reader.calls == []


@pytest.mark.skipif(
    os.name == "nt", reason="Windows filenames reject POSIX control characters"
)
def test_control_character_names_are_reported_as_unsafe(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "bad\x01.py").write_bytes(b"content\n")

    result, reader = _discover(root)

    assert result.skip_counts == {"unsafe_path": 1}
    assert reader.calls == []


@pytest.mark.skipif(
    os.name == "nt", reason="Surrogateescaped POSIX filename behavior is Linux-specific"
)
def test_surrogateescaped_names_are_reported_as_unsafe(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "bad\udcff.py").write_bytes(b"content\n")

    result, reader = _discover(root)

    assert result.skip_counts == {"unsafe_path": 1}
    assert reader.calls == []


@pytest.mark.skipif(
    os.name == "nt", reason="Symlink creation/semantics are platform-specific"
)
def test_symlink_entries_are_reported_without_reading_targets(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"outside\n")
    (root / "linked.py").symlink_to(outside)
    (root / "logo.png").symlink_to(outside)

    result, reader = _discover(root)

    assert result.skip_counts == {"unsafe_path": 1}
    assert reader.calls == []


@pytest.mark.skipif(sys.platform != "linux", reason="FIFO test requires Linux")
def test_fifo_entries_are_reported_as_unsafe(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    os.mkfifo(root / "pipe.py")

    result, reader = _discover(root)

    assert result.skip_counts == {"unsafe_path": 1}
    assert reader.calls == []


@pytest.mark.skipif(sys.platform != "linux", reason="FIFO test requires Linux")
def test_fifo_without_supported_extension_is_skipped_silently(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    os.mkfifo(root / "x")

    result, reader = _discover(root)

    assert result.skip_counts == {}
    assert result.warnings == ()
    assert reader.calls == []


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="Case-distinct paths require a case-sensitive filesystem",
)
def test_case_distinct_paths_are_preserved(tmp_path: Path) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "Case.py").write_bytes(b"upper\n")
    (root / "case.py").write_bytes(b"lower\n")

    result, _ = _discover(root)

    assert [item.path for item in result.files] == ["Case.py", "case.py"]


def test_entry_limit_matches_scan_tree_at_limit_and_limit_plus_one(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    for name in ("one.py", "two.py"):
        (root / name).write_bytes(b"source\n")
    monkeypatch.setattr(discovery, "MAX_TREE_ENTRIES", 2)
    monkeypatch.setattr(clone_module, "MAX_TREE_ENTRIES", 2)

    assert clone_module.scan_tree(root).entries == 2
    assert len(_discover(root)[0].files) == 2

    (root / "three.py").write_bytes(b"source\n")
    with pytest.raises(RepositoryTooLargeError):
        clone_module.scan_tree(root)
    with pytest.raises(RepositoryTooLargeError):
        _discover(root)


def test_depth_limit_matches_scan_tree_at_limit_and_limit_plus_one(
    tmp_path: Path, monkeypatch
) -> None:
    root = tmp_path / "repository"
    depth_two = root / "one" / "two"
    depth_two.mkdir(parents=True)
    monkeypatch.setattr(discovery, "MAX_TREE_DEPTH", 2)
    monkeypatch.setattr(clone_module, "MAX_TREE_DEPTH", 2)

    assert clone_module.scan_tree(root).max_depth == 2
    assert _discover(root)[0].files == ()

    (depth_two / "three").mkdir()
    with pytest.raises(RepositoryTooLargeError):
        clone_module.scan_tree(root)
    with pytest.raises(RepositoryTooLargeError):
        _discover(root)


def test_discovery_languages_match_clone_supported_extensions() -> None:
    assert set(discovery._LANGUAGES) == set(clone_module.SUPPORTED_EXTENSIONS)
