"""Bounded, in-memory Git history aggregation."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

DEFAULT_MAX_COMMITS = 5_000
MAX_GIT_OUTPUT_BYTES = 64 * 1024 * 1024
GIT_POLL_INTERVAL_SECONDS = 0.5
_READ_CHUNK_BYTES = 64 * 1024
_COMMIT_SHA_PATTERN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_NUMSTAT_COUNT_PATTERN = re.compile(rb"(?:\d+|-)\Z")
_COMMIT_MARKER = b"@commit"

DeadlineCheck = Callable[[], None]


class GitHistoryError(Exception):
    """A safe, user-facing failure while reading Git history."""

    def __init__(self) -> None:
        self.code = "git_history_failed"
        self.message = "Git history could not be analyzed."
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class GitCommitMonth:
    year: int
    month: int
    commits: int


@dataclass(frozen=True, slots=True)
class FileGitStats:
    path: str
    commit_count: int
    lines_added: int
    lines_removed: int
    contributors: int
    recent_commits: int
    modification_frequency: float
    first_commit_at: datetime


@dataclass(frozen=True, slots=True)
class RepositoryGitStats:
    commits_processed: int
    commits_available: int
    contributors: int
    files_changed: int
    history_truncated: bool
    commits_over_time: tuple[GitCommitMonth, ...]


@dataclass(frozen=True, slots=True)
class GitHistoryWarning:
    stage: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class GitHistoryResult:
    repository_stats: RepositoryGitStats
    file_stats: tuple[FileGitStats, ...]
    warnings: tuple[GitHistoryWarning, ...]
    undecodable_paths: int


@dataclass(slots=True)
class _FileAccumulator:
    commit_count: int = 0
    lines_added: int = 0
    lines_removed: int = 0
    recent_commits: int = 0
    first_commit_at: datetime | None = None
    first_effective_commit_at: datetime | None = None
    contributors: set[str] = field(default_factory=set)


def extract_git_history(
    repository_dir: Path,
    commit_sha: str,
    analyzed_paths: Iterable[str],
    *,
    now: datetime,
    deadline_check: DeadlineCheck | None = None,
    max_commits: int = DEFAULT_MAX_COMMITS,
    recent_window_days: int = 90,
) -> GitHistoryResult:
    """Aggregate commit and analyzed-file statistics without retaining commits."""
    if not isinstance(commit_sha, str) or not _COMMIT_SHA_PATTERN.fullmatch(commit_sha):
        raise GitHistoryError()
    if (
        isinstance(max_commits, bool)
        or not isinstance(max_commits, int)
        or max_commits < 1
    ):
        raise ValueError("max_commits must be a positive integer.")
    if (
        isinstance(recent_window_days, bool)
        or not isinstance(recent_window_days, int)
        or not 1 <= recent_window_days <= 3650
    ):
        raise ValueError("recent_window_days must be between 1 and 3650.")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime.")

    paths = frozenset(analyzed_paths)
    if any(not isinstance(path, str) for path in paths):
        raise ValueError("analyzed_paths must contain strings.")

    anchor = now.astimezone(UTC)
    log_argv = [
        "git",
        "-C",
        os.fspath(repository_dir),
        "log",
        f"--max-count={max_commits}",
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

    accumulators: dict[str, _FileAccumulator] = {}
    contributors: set[str] = set()
    commits_by_month: dict[tuple[int, int], int] = defaultdict(int)
    with _run_git_output(log_argv, deadline_check=deadline_check) as log_output:
        state = _parse_git_log(
            log_output,
            analyzed_paths=paths,
            anchor=anchor,
            recent_window_days=recent_window_days,
            max_commits=max_commits,
            accumulators=accumulators,
            contributors=contributors,
            commits_by_month=commits_by_month,
            deadline_check=deadline_check,
        )

    commits_available = state.commits_processed
    if state.commits_processed == max_commits:
        count_argv = [
            "git",
            "-C",
            os.fspath(repository_dir),
            "rev-list",
            "--no-merges",
            "--count",
            commit_sha,
            "--",
        ]
        with _run_git_output(count_argv, deadline_check=deadline_check) as count_output:
            commits_available = _read_commit_count(count_output)
        if commits_available < state.commits_processed:
            raise GitHistoryError()

    file_stats = tuple(
        _to_file_stats(path, accumulator, anchor)
        for path, accumulator in sorted(accumulators.items())
    )
    history_truncated = commits_available > state.commits_processed
    warnings: tuple[GitHistoryWarning, ...] = ()
    if history_truncated:
        warnings = (
            GitHistoryWarning(
                stage="git_history",
                code="history_truncated",
                message=(
                    "Git history truncated: processed "
                    f"{state.commits_processed} of {commits_available} commits."
                ),
            ),
        )

    repository_stats = RepositoryGitStats(
        commits_processed=state.commits_processed,
        commits_available=commits_available,
        contributors=len(contributors),
        files_changed=len(file_stats),
        history_truncated=history_truncated,
        commits_over_time=tuple(
            GitCommitMonth(year, month, count)
            for (year, month), count in sorted(commits_by_month.items())
        ),
    )
    return GitHistoryResult(
        repository_stats=repository_stats,
        file_stats=file_stats,
        warnings=warnings,
        undecodable_paths=state.undecodable_paths,
    )


@dataclass(frozen=True, slots=True)
class _ParseState:
    commits_processed: int
    undecodable_paths: int


def _parse_git_log(
    stream: BinaryIO,
    *,
    analyzed_paths: frozenset[str],
    anchor: datetime,
    recent_window_days: int,
    max_commits: int,
    accumulators: dict[str, _FileAccumulator],
    contributors: set[str],
    commits_by_month: dict[tuple[int, int], int],
    deadline_check: DeadlineCheck | None,
) -> _ParseState:
    fields = iter(_iter_nul_fields(stream, deadline_check=deadline_check))
    current_author: str | None = None
    current_raw_date: datetime | None = None
    current_effective_date: datetime | None = None
    commits_processed = 0
    undecodable_paths = 0
    recent_cutoff = anchor - timedelta(days=recent_window_days)

    for field_bytes in fields:
        if field_bytes == _COMMIT_MARKER:
            try:
                commit_sha = next(fields)
                email_bytes = next(fields)
                name_bytes = next(fields)
                date_bytes = next(fields)
            except StopIteration:
                raise GitHistoryError() from None
            if not _is_sha_bytes(commit_sha):
                raise GitHistoryError()
            try:
                email = email_bytes.decode("utf-8", errors="strict")
                name = name_bytes.decode("utf-8", errors="strict")
                parsed_date = datetime.fromisoformat(
                    date_bytes.decode("ascii", errors="strict")
                )
            except (UnicodeDecodeError, ValueError):
                raise GitHistoryError() from None
            if parsed_date.tzinfo is None or parsed_date.utcoffset() is None:
                raise GitHistoryError()
            commit_date = parsed_date.astimezone(UTC)

            commits_processed += 1
            if commits_processed > max_commits:
                raise GitHistoryError()
            current_raw_date = commit_date
            current_effective_date = min(commit_date, anchor)
            current_author = _normalize_contributor(email, name)
            if current_author is not None:
                contributors.add(current_author)
            month_key = (current_effective_date.year, current_effective_date.month)
            commits_by_month[month_key] = commits_by_month.get(month_key, 0) + 1
            continue

        if not field_bytes:
            continue
        if current_raw_date is None or current_effective_date is None:
            raise GitHistoryError()

        numstat = field_bytes.removeprefix(b"\n")
        if numstat.startswith(b"\r\n"):
            numstat = numstat[2:]
        if not numstat:
            continue
        added_bytes, removed_bytes, path_bytes = _parse_numstat(numstat)
        try:
            path = path_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            undecodable_paths += 1
            continue
        if path not in analyzed_paths:
            continue

        accumulator = accumulators.setdefault(path, _FileAccumulator())
        accumulator.commit_count += 1
        accumulator.lines_added += _parse_numstat_count(added_bytes)
        accumulator.lines_removed += _parse_numstat_count(removed_bytes)
        if current_author is not None:
            accumulator.contributors.add(current_author)
        if (
            accumulator.first_commit_at is None
            or current_raw_date < accumulator.first_commit_at
        ):
            accumulator.first_commit_at = current_raw_date
        if (
            accumulator.first_effective_commit_at is None
            or current_effective_date < accumulator.first_effective_commit_at
        ):
            accumulator.first_effective_commit_at = current_effective_date
        if current_effective_date >= recent_cutoff:
            accumulator.recent_commits += 1

    if commits_processed == 0:
        raise GitHistoryError()
    return _ParseState(commits_processed, undecodable_paths)


def _iter_nul_fields(
    stream: BinaryIO, *, deadline_check: DeadlineCheck | None
) -> Iterator[bytes]:
    pending = bytearray()
    while True:
        if deadline_check is not None:
            deadline_check()
        chunk = stream.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        pending.extend(chunk)
        start = 0
        while True:
            separator = pending.find(b"\0", start)
            if separator < 0:
                break
            yield bytes(pending[start:separator])
            start = separator + 1
        if start:
            del pending[:start]
    if pending:
        raise GitHistoryError()


def _parse_numstat(record: bytes) -> tuple[bytes, bytes, bytes]:
    first_tab = record.find(b"\t")
    second_tab = record.find(b"\t", first_tab + 1)
    if first_tab <= 0 or second_tab <= first_tab + 1:
        raise GitHistoryError()
    added = record[:first_tab]
    removed = record[first_tab + 1 : second_tab]
    path = record[second_tab + 1 :]
    if not path or not _NUMSTAT_COUNT_PATTERN.fullmatch(added):
        raise GitHistoryError()
    if not _NUMSTAT_COUNT_PATTERN.fullmatch(removed):
        raise GitHistoryError()
    return added, removed, path


def _parse_numstat_count(value: bytes) -> int:
    if value == b"-":
        return 0
    try:
        return int(value)
    except ValueError:
        raise GitHistoryError() from None


def _normalize_contributor(email: str, name: str) -> str | None:
    normalized_email = email.strip().lower()
    if normalized_email:
        return normalized_email
    normalized_name = name.strip().casefold()
    return normalized_name or None


def _to_file_stats(
    path: str, accumulator: _FileAccumulator, anchor: datetime
) -> FileGitStats:
    first_commit_at = accumulator.first_commit_at
    first_effective_commit_at = accumulator.first_effective_commit_at
    if first_commit_at is None or first_effective_commit_at is None:
        raise GitHistoryError()
    span_days = max(
        30.0,
        (anchor - first_effective_commit_at).total_seconds() / 86_400,
    )
    return FileGitStats(
        path=path,
        commit_count=accumulator.commit_count,
        lines_added=accumulator.lines_added,
        lines_removed=accumulator.lines_removed,
        contributors=len(accumulator.contributors),
        recent_commits=accumulator.recent_commits,
        modification_frequency=accumulator.commit_count * 30 / span_days,
        first_commit_at=first_commit_at,
    )


def _is_sha_bytes(value: bytes) -> bool:
    return len(value) in {40, 64} and all(byte in b"0123456789abcdef" for byte in value)


def _read_commit_count(stream: BinaryIO) -> int:
    raw_count = stream.read(64)
    if len(raw_count) == 64 or stream.read(1):
        raise GitHistoryError()
    if re.fullmatch(rb"\d+\n?", raw_count) is None:
        raise GitHistoryError() from None
    try:
        return int(raw_count.rstrip(b"\n"))
    except ValueError:
        raise GitHistoryError() from None


@contextmanager
def _run_git_output(
    argv: list[str], *, deadline_check: DeadlineCheck | None
) -> Iterator[BinaryIO]:
    if deadline_check is not None:
        deadline_check()
    environment = _git_environment()
    is_windows = os.name == "nt"
    try:
        output = tempfile.TemporaryFile(mode="w+b")
    except OSError:
        raise GitHistoryError() from None
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.DEVNULL,
            env=environment,
            shell=False,
            start_new_session=not is_windows,
            creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if is_windows else 0),
        )
    except (OSError, ValueError):
        output.close()
        raise GitHistoryError() from None

    try:
        while True:
            try:
                return_code = process.wait(timeout=GIT_POLL_INTERVAL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if deadline_check is not None:
                    deadline_check()
                if os.fstat(output.fileno()).st_size > MAX_GIT_OUTPUT_BYTES:
                    raise GitHistoryError() from None
        if deadline_check is not None:
            deadline_check()
        if os.fstat(output.fileno()).st_size > MAX_GIT_OUTPUT_BYTES:
            raise GitHistoryError()
        if return_code != 0:
            raise GitHistoryError()
        output.seek(0)
        yield output
    except BaseException as original_error:
        if process.poll() is None:
            try:
                _kill_process_tree(process)
            except BaseException as kill_error:
                try:
                    process.kill()
                    process.wait()
                except BaseException as fallback_error:
                    raise original_error from BaseExceptionGroup(
                        "Git process-tree termination failed.",
                        [kill_error, fallback_error],
                    )
                raise original_error from kill_error
        raise
    finally:
        output.close()


def _git_environment() -> dict[str, str]:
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
    return environment


def _kill_process_tree(process: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()
            raise GitHistoryError() from None
        if result.returncode != 0:
            process.kill()
            process.wait()
            raise GitHistoryError()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            process.kill()
            process.wait()
            raise GitHistoryError() from None
    process.wait()
