from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from app.git import history
from app.git.history import (
    DEFAULT_MAX_COMMITS,
    FileGitStats,
    GitHistoryError,
    extract_git_history,
)

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
ROOT_DATE = "2026-08-01T10:00:00+00:00"
RECENT_DATE = "2026-09-20T10:00:00+00:00"
EMPTY_DATE = "2026-12-10T10:00:00+00:00"
FUTURE_DATE = "2027-01-01T10:00:00+00:00"


def _git_environment(
    *,
    author: tuple[str, str] | None = None,
    date: str | None = None,
) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GIT_")
    }
    environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    if author is not None and date is not None:
        name, email = author
        environment.update(
            {
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
                "GIT_AUTHOR_DATE": date,
                "GIT_COMMITTER_DATE": date,
            }
        )
    return environment


def _git(
    repository: Path,
    *args: str,
    input_bytes: bytes | None = None,
    author: tuple[str, str] | None = None,
    date: str | None = None,
) -> bytes:
    command = ["git", "-C", str(repository), *args]
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": _git_environment(author=author, date=date),
        "shell": False,
        "check": True,
    }
    if input_bytes is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = input_bytes
    completed = subprocess.run(command, **kwargs)
    return completed.stdout


def _hash_blob(repository: Path, content: bytes) -> str:
    return (
        _git(repository, "hash-object", "-w", "--stdin", input_bytes=content)
        .decode("ascii")
        .strip()
    )


def _tree_with_entries(repository: Path, entries: list[tuple[str, str]]) -> str:
    input_bytes = bytearray()
    for path, blob in entries:
        input_bytes.extend(f"100644 blob {blob}\t".encode("ascii"))
        input_bytes.extend(path.encode("utf-8"))
        input_bytes.append(0)
    return (
        _git(repository, "mktree", "-z", input_bytes=bytes(input_bytes))
        .decode("ascii")
        .strip()
    )


def _commit_tree(
    repository: Path,
    tree: str,
    message: str,
    *,
    author: tuple[str, str],
    date: str,
    parent: str | None = None,
) -> str:
    args = ["commit-tree", tree]
    if parent is not None:
        args.extend(["-p", parent])
    args.extend(["-m", message])
    return (
        _git(
            repository,
            *args,
            author=author,
            date=date,
        )
        .decode("ascii")
        .strip()
    )


def _make_history_repository(
    root: Path,
    *,
    root_date: str = ROOT_DATE,
    recent_date: str = RECENT_DATE,
    empty_date: str = EMPTY_DATE,
    future_date: str = FUTURE_DATE,
) -> tuple[Path, str, tuple[str, ...]]:
    repository = root / "repository"
    repository.mkdir()
    _git(repository, "init", "--initial-branch=main", "--quiet")

    contents = {
        "@commit.py": b"marker = True\n",
        "binary.dat": b"\x00\xff\x01\x00",
        "normal.py": b"value = 1\n",
        "unicodé.py": b"unicode\n",
    }
    blobs = {
        path: _hash_blob(repository, content) for path, content in contents.items()
    }
    for path in ("@commit.py", "binary.dat", "normal.py", "unicodé.py"):
        _git(
            repository,
            "update-index",
            "--add",
            "--cacheinfo",
            f"100644,{blobs[path]},{path}",
        )
    indexed_tree = _git(repository, "write-tree").decode("ascii").strip()
    existing_entries = _git(repository, "ls-tree", "-rz", indexed_tree)
    unusual_entries = bytearray(existing_entries)
    for path, content in (
        ("line\nbreak.py", b"line = True\n"),
        ("tab\tname.py", b"tab = True\n"),
    ):
        blob = _hash_blob(repository, content)
        unusual_entries.extend(f"100644 blob {blob}\t".encode("ascii"))
        unusual_entries.extend(path.encode("utf-8"))
        unusual_entries.append(0)
    root_tree = (
        _git(repository, "mktree", "-z", input_bytes=bytes(unusual_entries))
        .decode("ascii")
        .strip()
    )

    alice = ("Alice", "Alice@Example.Invalid")
    root_commit = _commit_tree(
        repository,
        root_tree,
        "root",
        author=alice,
        date=root_date,
    )

    contents["normal.py"] = b"value = 2\n"
    blobs["normal.py"] = _hash_blob(repository, contents["normal.py"])
    second_entries = [(path, blob) for path, blob in blobs.items()] + [
        ("line\nbreak.py", _hash_blob(repository, b"line = True\n")),
        ("tab\tname.py", _hash_blob(repository, b"tab = True\n")),
    ]
    second_tree = _tree_with_entries(repository, second_entries)
    second_commit = _commit_tree(
        repository,
        second_tree,
        "boundary change",
        author=("Alice", "alice@example.invalid"),
        date=recent_date,
        parent=root_commit,
    )
    empty_commit = _commit_tree(
        repository,
        second_tree,
        "no file changes",
        author=("Alice", "ALICE@example.invalid"),
        date=empty_date,
        parent=second_commit,
    )

    contents["normal.py"] = b"value = 3\n"
    blobs["normal.py"] = _hash_blob(repository, contents["normal.py"])
    future_entries = [(path, blob) for path, blob in blobs.items()] + [
        ("line\nbreak.py", _hash_blob(repository, b"line = True\n")),
        ("tab\tname.py", _hash_blob(repository, b"tab = True\n")),
    ]
    future_tree = _tree_with_entries(repository, future_entries)
    head = _commit_tree(
        repository,
        future_tree,
        "future change",
        author=("Bob", "Bob@example.invalid"),
        date=future_date,
        parent=empty_commit,
    )
    _git(repository, "update-ref", "refs/heads/main", head)
    paths = (
        "@commit.py",
        "binary.dat",
        "line\nbreak.py",
        "normal.py",
        "tab\tname.py",
        "unicodé.py",
    )
    return repository, head, paths


@pytest.fixture
def history_repository(
    tmp_path: Path,
) -> tuple[Path, str, tuple[str, ...]]:
    return _make_history_repository(tmp_path)


def test_extracts_history_and_preserves_odd_paths(
    history_repository: tuple[Path, str, tuple[str, ...]],
) -> None:
    repository, head, paths = history_repository

    result = extract_git_history(
        repository,
        head,
        (*paths, "not-analyzed.py"),
        now=NOW,
    )

    stats = result.repository_stats
    assert stats.commits_processed == 4
    assert stats.commits_available == 4
    assert stats.contributors == 2
    assert stats.files_changed == 6
    assert not stats.history_truncated
    assert [
        (item.year, item.month, item.commits) for item in stats.commits_over_time
    ] == [
        (2026, 8, 1),
        (2026, 9, 1),
        (2026, 12, 2),
    ]
    assert result.undecodable_paths == 0
    assert tuple(item.path for item in result.file_stats) == tuple(sorted(paths))

    by_path = {item.path: item for item in result.file_stats}
    assert by_path["@commit.py"].commit_count == 1
    assert by_path["line\nbreak.py"].commit_count == 1
    assert by_path["tab\tname.py"].commit_count == 1
    assert by_path["unicodé.py"].commit_count == 1
    assert by_path["binary.dat"].lines_added == 0
    assert by_path["binary.dat"].lines_removed == 0

    normal = by_path["normal.py"]
    assert normal.commit_count == 3
    assert normal.lines_added == 3
    assert normal.lines_removed == 2
    assert normal.contributors == 2
    assert normal.recent_commits == 2
    assert normal.first_commit_at == datetime(2026, 8, 1, 10, tzinfo=UTC)
    assert normal.modification_frequency == pytest.approx(3 * 30 / 140)
    assert "not-analyzed.py" not in by_path
    assert result.warnings == ()


def test_commit_cap_counts_available_history_and_warns(
    history_repository: tuple[Path, str, tuple[str, ...]],
) -> None:
    repository, head, paths = history_repository

    result = extract_git_history(
        repository,
        head,
        paths,
        now=NOW,
        max_commits=2,
    )

    assert DEFAULT_MAX_COMMITS == 5_000
    assert result.repository_stats.commits_processed == 2
    assert result.repository_stats.commits_available == 4
    assert result.repository_stats.history_truncated
    assert result.repository_stats.files_changed == 1
    assert result.warnings[0].stage == "git_history"
    assert result.warnings[0].code == "history_truncated"
    assert result.warnings[0].message == (
        "Git history truncated: processed 2 of 4 commits."
    )


def test_minimum_frequency_span_clamps_future_commit_months(
    tmp_path: Path,
) -> None:
    repository, head, paths = _make_history_repository(
        tmp_path,
        root_date="2026-08-06T10:00:00+00:00",
    )
    anchor = datetime(2026, 8, 5, 10, 0, tzinfo=UTC)

    result = extract_git_history(repository, head, paths, now=anchor)

    normal = next(item for item in result.file_stats if item.path == "normal.py")
    assert normal.modification_frequency == 3.0
    assert all(
        (item.year, item.month) <= (anchor.year, anchor.month)
        for item in result.repository_stats.commits_over_time
    )
    assert [
        (item.year, item.month, item.commits)
        for item in result.repository_stats.commits_over_time
    ] == [(2026, 8, 4)]


def test_invalid_commit_sha_fails_without_git(
    tmp_path: Path,
) -> None:
    with pytest.raises(GitHistoryError) as error:
        extract_git_history(
            tmp_path,
            "not-a-commit",
            (),
            now=NOW,
        )

    assert error.value.code == "git_history_failed"
    assert error.value.message == "Git history could not be analyzed."


def test_environment_drops_inherited_git_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "untrusted-global")
    monkeypatch.setenv("GIT_DIR", "untrusted-dir")
    monkeypatch.setenv("GIT_CUSTOM", "untrusted-value")

    environment = history._git_environment()

    assert environment["GIT_TERMINAL_PROMPT"] == "0"
    assert environment["GIT_CONFIG_NOSYSTEM"] == "1"
    assert environment["GIT_CONFIG_GLOBAL"] == os.devnull
    assert "GIT_DIR" not in environment
    assert "GIT_CUSTOM" not in environment


def test_git_command_uses_argv_and_hardened_environment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    commit_sha = "a" * 40
    expected_output = (
        b"\0@commit\0"
        + commit_sha.encode("ascii")
        + b"\0author@example.invalid\0Author\0"
        + b"2026-12-19T10:00:00Z\0"
    )
    captured: dict[str, Any] = {}

    class CompletedProcess:
        pid = 125
        returncode = 0

        def poll(self) -> int:
            return 0

        def kill(self) -> None:
            raise AssertionError("completed process should not be killed")

        def wait(self, timeout: float | None = None) -> int:
            return 0

    def start_process(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        kwargs["stdout"].write(expected_output)
        return CompletedProcess()

    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "untrusted-global")
    monkeypatch.setenv("GIT_DIR", "untrusted-dir")
    monkeypatch.setattr(history.subprocess, "Popen", start_process)

    result = extract_git_history(tmp_path, commit_sha, (), now=NOW)

    kwargs = captured["kwargs"]
    assert captured["args"] == [
        "git",
        "-C",
        str(tmp_path),
        "log",
        "--max-count=5000",
        "--no-merges",
        "--no-renames",
        "--numstat",
        "-z",
        "--date=iso-strict",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--format=%x00@commit%x00%H%x00%ae%x00%an%x00%aI",
        commit_sha,
        "--",
    ]
    assert kwargs["shell"] is False
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.DEVNULL
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert kwargs["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert kwargs["env"]["GIT_CONFIG_GLOBAL"] == os.devnull
    assert "GIT_DIR" not in kwargs["env"]
    assert result.repository_stats.commits_processed == 1


@pytest.mark.parametrize(
    ("email", "name", "expected"),
    [
        (" Alice@Example.Invalid ", "Ignored", "alice@example.invalid"),
        ("", "  ALICE  ", "alice"),
        (" ", " ", None),
    ],
)
def test_contributor_normalization_is_in_memory_only(
    email: str,
    name: str,
    expected: str | None,
) -> None:
    assert history._normalize_contributor(email, name) == expected


def test_non_utf8_git_path_is_counted_and_skipped() -> None:
    raw = (
        b"\0@commit\0"
        + b"a" * 40
        + b"\0author@example.invalid\0Author\0"
        + b"2026-12-19T10:00:00Z\0"
        + b"\n1\t0\t\xff.py\0"
    )
    accumulators: dict[str, history._FileAccumulator] = {}
    contributors: set[str] = set()
    months: dict[tuple[int, int], int] = {}

    parsed = history._parse_git_log(
        _bytes_stream(raw),
        analyzed_paths=frozenset({"\ufffd.py"}),
        anchor=NOW,
        recent_window_days=90,
        max_commits=1,
        accumulators=accumulators,
        contributors=contributors,
        commits_by_month=months,
        deadline_check=None,
    )

    assert parsed.undecodable_paths == 1
    assert accumulators == {}


def _bytes_stream(raw: bytes) -> BytesIO:
    return BytesIO(raw)


def test_deadline_exception_propagates_after_killing_git(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    killed: list[bool] = []

    class FakeProcess:
        pid = 123
        returncode = None

        def poll(self) -> int | None:
            return self.returncode

        def kill(self) -> None:
            killed.append(True)
            self.returncode = -9

        def wait(self, timeout: float | None = None) -> int:
            if self.returncode is None:
                raise subprocess.TimeoutExpired("git", timeout)
            return self.returncode

    process = FakeProcess()
    monkeypatch.setattr(history.subprocess, "Popen", lambda *args, **kwargs: process)

    def kill_fake_process(fake_process: FakeProcess) -> None:
        killed.append(True)
        fake_process.returncode = -9

    monkeypatch.setattr(history, "_kill_process_tree", kill_fake_process)

    class DeadlineReached(Exception):
        pass

    calls = 0

    def check_deadline() -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise DeadlineReached()

    with pytest.raises(DeadlineReached):
        extract_git_history(
            tmp_path,
            "a" * 40,
            (),
            now=NOW,
            deadline_check=check_deadline,
        )

    assert killed == [True]


def test_git_output_cap_and_malformed_output_fail(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class CompletedProcess:
        pid = 124
        returncode = 0

        def __init__(self, output: bytes) -> None:
            self.output = output

        def poll(self) -> int:
            return 0

        def kill(self) -> None:
            raise AssertionError("completed process should not be killed")

        def wait(self, timeout: float | None = None) -> int:
            if self.returncode is None:
                raise subprocess.TimeoutExpired("git", timeout)
            return 0

    def run_with_output(output: bytes, *, still_running: bool = False):
        def start_process(_args, **kwargs):
            kwargs["stdout"].write(output)
            kwargs["stdout"].flush()
            process = CompletedProcess(output)
            if still_running:
                process.returncode = None
            return process

        monkeypatch.setattr(history.subprocess, "Popen", start_process)

    monkeypatch.setattr(history, "MAX_GIT_OUTPUT_BYTES", 8)
    run_with_output(b"x" * 9)
    with pytest.raises(GitHistoryError):
        with history._run_git_output(["git"], deadline_check=None):
            pass

    monkeypatch.setattr(history, "MAX_GIT_OUTPUT_BYTES", 1024)
    run_with_output(b"malformed\0")
    with pytest.raises(GitHistoryError):
        with history._run_git_output(["git"], deadline_check=None) as output:
            history._parse_git_log(
                output,
                analyzed_paths=frozenset(),
                anchor=NOW,
                recent_window_days=90,
                max_commits=1,
                accumulators={},
                contributors=set(),
                commits_by_month={},
                deadline_check=None,
            )


def test_nonzero_git_exit_maps_to_safe_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    class FailedProcess:
        pid = 126
        returncode = 1

        def poll(self) -> int:
            return 1

        def kill(self) -> None:
            raise AssertionError("completed process should not be killed")

        def wait(self, timeout: float | None = None) -> int:
            return 1

    monkeypatch.setattr(
        history.subprocess, "Popen", lambda *args, **kwargs: FailedProcess()
    )

    with pytest.raises(GitHistoryError) as error:
        extract_git_history(tmp_path, "a" * 40, (), now=NOW)

    assert error.value.code == "git_history_failed"
    assert error.value.message == "Git history could not be analyzed."


def test_output_cap_kills_running_git(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    killed: list[bool] = []

    class RunningProcess:
        pid = 127
        returncode: int | None = None

        def poll(self) -> int | None:
            return self.returncode

        def wait(self, timeout: float | None = None) -> int:
            if self.returncode is None:
                raise subprocess.TimeoutExpired("git", timeout)
            return self.returncode

        def kill(self) -> None:
            self.returncode = -9

    process = RunningProcess()

    def start_process(_args, **kwargs):
        kwargs["stdout"].write(b"x" * 9)
        kwargs["stdout"].flush()
        return process

    def kill_process(fake_process: RunningProcess) -> None:
        killed.append(True)
        fake_process.returncode = -9

    monkeypatch.setattr(history, "MAX_GIT_OUTPUT_BYTES", 8)
    monkeypatch.setattr(history.subprocess, "Popen", start_process)
    monkeypatch.setattr(history, "_kill_process_tree", kill_process)

    with pytest.raises(GitHistoryError):
        extract_git_history(tmp_path, "a" * 40, (), now=NOW)

    assert killed == [True]


@pytest.mark.parametrize(
    "raw",
    [
        b"\0@commit\0",
        b"\0@commit\0bad-sha\0email\0name\0" + b"2026-12-19T10:00:00Z\0",
        b"\0@commit\0" + b"a" * 40 + b"\0email\0name\0" + b"2026-12-19T10:00:00\0",
        b"\0@commit\0"
        + b"a" * 40
        + b"\0email\0name\0"
        + b"2026-12-19T10:00:00Z\0\nmissing-tabs\0",
        b"\0@commit\0"
        + b"a" * 40
        + b"\0email\0name\0"
        + b"2026-12-19T10:00:00Z\0\nx\t0\tfile.py\0",
        b"\0@commit\0"
        + b"a" * 40
        + b"\0email\0name\0"
        + b"2026-12-19T10:00:00Z\0\n1\t0\tfile.py",
        b"\n1\t0\tfile.py\0",
    ],
    ids=[
        "truncated-header",
        "bad-sha",
        "naive-date",
        "numstat-without-tabs",
        "non-numeric-count",
        "missing-final-nul",
        "numstat-before-commit",
    ],
)
def test_malformed_git_log_streams_fail(raw: bytes) -> None:
    with pytest.raises(GitHistoryError):
        history._parse_git_log(
            _bytes_stream(raw),
            analyzed_paths=frozenset({"file.py"}),
            anchor=NOW,
            recent_window_days=90,
            max_commits=10,
            accumulators={},
            contributors=set(),
            commits_by_month={},
            deadline_check=None,
        )


def test_real_process_tree_helper_kills_harmless_child() -> None:
    is_windows = os.name == "nt"
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
        start_new_session=not is_windows,
        creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if is_windows else 0),
    )
    started_at = time.monotonic()
    try:
        history._kill_process_tree(process)
        assert process.poll() is not None
        assert time.monotonic() - started_at < 5
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_file_stats_are_frozen() -> None:
    stats = FileGitStats(
        path="a.py",
        commit_count=1,
        lines_added=1,
        lines_removed=0,
        contributors=1,
        recent_commits=1,
        modification_frequency=1.0,
        first_commit_at=NOW,
    )

    with pytest.raises(AttributeError):
        stats.path = "changed.py"  # type: ignore[misc]
