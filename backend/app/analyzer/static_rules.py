"""Pure static findings for threshold rules and bounded duplicate detection.

Threshold defaults are complexity > 10, function length > 50 LOC, file size
> 500 LOC, and imports > 20. Threshold findings are LOW through 2x threshold
and MEDIUM above 2x; this module does not emit HIGH static severities.

Duplicate detection drops comments, whitespace, and import statements; it
normalizes identifiers but preserves literal spelling. Repeated boilerplate
and short wrappers can still match, while the minimum token span and scan caps
can miss shorter or later duplicates. Fingerprints are 64-bit BLAKE2b values;
collisions are not verified and have negligible probability.
"""

from __future__ import annotations

import hashlib
import struct
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Literal

from tree_sitter import Language, Node

from app.analyzer.metrics import MetricsResult
from app.analyzer.parser import ParseResult, parse_source

FileKind = Literal["source", "test"]
LanguageName = Literal["python", "javascript", "typescript"]
StaticSeverity = Literal["LOW", "MEDIUM"]
StaticFindingType = Literal[
    "high_complexity",
    "long_function",
    "large_file",
    "too_many_imports",
    "duplicate_code",
]

FINDING_TYPE_HIGH_COMPLEXITY: Final = "high_complexity"
FINDING_TYPE_LONG_FUNCTION: Final = "long_function"
FINDING_TYPE_LARGE_FILE: Final = "large_file"
FINDING_TYPE_TOO_MANY_IMPORTS: Final = "too_many_imports"
FINDING_TYPE_DUPLICATE_CODE: Final = "duplicate_code"
STATIC_FINDING_TYPES: Final[tuple[StaticFindingType, ...]] = (
    FINDING_TYPE_HIGH_COMPLEXITY,
    FINDING_TYPE_LONG_FUNCTION,
    FINDING_TYPE_LARGE_FILE,
    FINDING_TYPE_TOO_MANY_IMPORTS,
    FINDING_TYPE_DUPLICATE_CODE,
)
STATIC_SEVERITIES: Final[tuple[StaticSeverity, ...]] = ("LOW", "MEDIUM")

_FINGERPRINT_BYTES: Final = 8
_UINT32_MAX: Final = (1 << 32) - 1
_WINDOW_RECORD: Final = struct.Struct(">QII")
_ENDPOINT_RECORD: Final = struct.Struct(">IIIIIII")


@dataclass(frozen=True, slots=True)
class StaticThresholds:
    complexity: int = 10
    function_loc: int = 50
    file_loc: int = 500
    imports: int = 20

    def __post_init__(self) -> None:
        for name, value in (
            ("complexity", self.complexity),
            ("function_loc", self.function_loc),
            ("file_loc", self.file_loc),
            ("imports", self.imports),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} threshold must be a nonnegative integer.")


DEFAULT_THRESHOLDS: Final = StaticThresholds()


@dataclass(frozen=True, slots=True)
class StaticFileInput:
    path: str
    kind: FileKind
    language: LanguageName
    metrics: MetricsResult

    def __post_init__(self) -> None:
        if not self.path:
            raise ValueError("path must not be empty.")
        if self.kind not in ("source", "test"):
            raise ValueError("kind must be 'source' or 'test'.")
        if self.language not in ("python", "javascript", "typescript"):
            raise ValueError("language must be a discovery language value.")


@dataclass(frozen=True, slots=True)
class StaticFinding:
    type: StaticFindingType
    severity: StaticSeverity
    path: str
    line: int | None
    message: str
    measured_value: int | None
    threshold: int | None


@dataclass(frozen=True, slots=True)
class DuplicateScanLimits:
    max_source_bytes: int = 8 * 1024 * 1024
    max_total_tokens: int = 500_000
    max_tokens_per_file: int = 100_000
    max_findings: int = 1_000
    minimum_span_tokens: int = 100

    def __post_init__(self) -> None:
        for name, value in (
            ("max_source_bytes", self.max_source_bytes),
            ("max_total_tokens", self.max_total_tokens),
            ("max_tokens_per_file", self.max_tokens_per_file),
            ("max_findings", self.max_findings),
            ("minimum_span_tokens", self.minimum_span_tokens),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer.")


DEFAULT_DUPLICATE_SCAN_LIMITS: Final = DuplicateScanLimits()


@dataclass(frozen=True, slots=True)
class DuplicateScanResult:
    findings: tuple[StaticFinding, ...]
    truncation_reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _TokenKinds:
    identifiers: frozenset[str]
    strings: frozenset[str]
    literals: frozenset[str]
    comments: frozenset[str]
    imports: frozenset[str]


@dataclass(slots=True)
class _ScannedFile:
    path: str
    kind: FileKind
    language: LanguageName
    token_lines: array
    token_fingerprints: bytearray
    window_fingerprints: bytearray
    occupied: bytearray


@dataclass(frozen=True, slots=True)
class _CloneCandidate:
    file_index: int
    token_index: int
    peer_file_index: int
    peer_token_index: int
    span_tokens: int


@dataclass(frozen=True, slots=True)
class _RankedFinding:
    finding: StaticFinding
    span_tokens: int
    token_index: int
    peer_path: str
    peer_line: int
    peer_token_index: int

    def sort_key(self) -> tuple[int, str, int, int, str, int, int]:
        line = self.finding.line if self.finding.line is not None else 0
        return (
            -self.span_tokens,
            self.finding.path,
            line,
            self.token_index,
            self.peer_path,
            self.peer_line,
            self.peer_token_index,
        )


def _severity(measured_value: int, threshold: int) -> StaticSeverity:
    return "LOW" if measured_value <= 2 * threshold else "MEDIUM"


def check_thresholds(
    file: StaticFileInput, thresholds: StaticThresholds
) -> tuple[StaticFinding, ...]:
    """Return deterministic threshold findings for one in-memory metrics result."""
    metrics = file.metrics
    if not metrics.usable:
        if metrics.file_metrics is not None or metrics.definitions or metrics.units:
            raise ValueError("Unusable metrics must not contain metrics or units.")
        return ()
    if metrics.file_metrics is None:
        raise ValueError("Usable metrics must contain file_metrics.")

    findings: list[StaticFinding] = []
    for definition in metrics.definitions:
        if definition.complexity > thresholds.complexity:
            findings.append(
                StaticFinding(
                    type=FINDING_TYPE_HIGH_COMPLEXITY,
                    severity=_severity(definition.complexity, thresholds.complexity),
                    path=file.path,
                    line=definition.start_line,
                    message=(
                        f"High complexity - {definition.complexity} "
                        f"(threshold {thresholds.complexity})"
                    ),
                    measured_value=definition.complexity,
                    threshold=thresholds.complexity,
                )
            )
        if definition.loc > thresholds.function_loc:
            findings.append(
                StaticFinding(
                    type=FINDING_TYPE_LONG_FUNCTION,
                    severity=_severity(definition.loc, thresholds.function_loc),
                    path=file.path,
                    line=definition.start_line,
                    message=(
                        f"Long function - {definition.loc} LOC "
                        f"(threshold {thresholds.function_loc} LOC)"
                    ),
                    measured_value=definition.loc,
                    threshold=thresholds.function_loc,
                )
            )

    file_metrics = metrics.file_metrics
    if file_metrics.loc > thresholds.file_loc:
        findings.append(
            StaticFinding(
                type=FINDING_TYPE_LARGE_FILE,
                severity=_severity(file_metrics.loc, thresholds.file_loc),
                path=file.path,
                line=None,
                message=(
                    f"Large file - {file_metrics.loc} LOC "
                    f"(threshold {thresholds.file_loc} LOC)"
                ),
                measured_value=file_metrics.loc,
                threshold=thresholds.file_loc,
            )
        )
    if file_metrics.imports > thresholds.imports:
        findings.append(
            StaticFinding(
                type=FINDING_TYPE_TOO_MANY_IMPORTS,
                severity=_severity(file_metrics.imports, thresholds.imports),
                path=file.path,
                line=None,
                message=(
                    f"Too many imports - {file_metrics.imports} "
                    f"(threshold {thresholds.imports})"
                ),
                measured_value=file_metrics.imports,
                threshold=thresholds.imports,
            )
        )

    return tuple(
        sorted(
            findings,
            key=lambda finding: (
                finding.line if finding.line is not None else _UINT32_MAX,
                finding.type,
                finding.measured_value if finding.measured_value is not None else 0,
            ),
        )
    )


def _token_kinds(parsed: ParseResult) -> _TokenKinds:
    language: Language = parsed.tree.language
    named_types = frozenset(
        language.node_kind_for_id(node_id)
        for node_id in range(language.node_kind_count)
        if language.node_kind_is_named(node_id)
    )
    identifiers = frozenset(
        node_type for node_type in named_types if "identifier" in node_type
    )
    comments = frozenset(
        node_type for node_type in named_types if "comment" in node_type
    )

    if parsed.language == "python":
        strings = frozenset({"string", "concatenated_string"})
        literals = strings | frozenset(
            {"ellipsis", "false", "float", "integer", "none", "true"}
        )
        imports = frozenset({"import_from_statement", "import_statement"})
    elif parsed.language in ("javascript", "typescript", "tsx"):
        strings = frozenset({"string", "template_string"})
        literals = strings | frozenset({"false", "null", "number", "true"})
        imports = frozenset({"import_statement"})
    else:
        raise ValueError(f"Unsupported parser language: {parsed.language}")

    missing_types = (identifiers | literals | comments | imports) - named_types
    if missing_types:
        raise RuntimeError(
            f"Tree-sitter grammar metadata is missing node kinds: "
            f"{', '.join(sorted(missing_types))}"
        )
    return _TokenKinds(identifiers, strings, literals, comments, imports)


def _iter_tokens(root: Node, kinds: _TokenKinds) -> Iterator[tuple[str, bytes, int]]:
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in kinds.comments or node.type in kinds.imports:
            continue
        if node.is_missing:
            continue
        if node.type in kinds.strings:
            raw = node.text
            if raw is None:
                raise RuntimeError("Tree-sitter string node has no source text.")
            yield "literal", raw, node.start_point.row + 1
            continue
        if node.type in kinds.literals:
            raw = node.text
            if raw is None:
                raise RuntimeError("Tree-sitter literal node has no source text.")
            yield "literal", raw, node.start_point.row + 1
            continue
        if node.type in kinds.identifiers:
            yield "identifier", b"IDENTIFIER", node.start_point.row + 1
            continue
        if node.child_count == 0:
            raw = node.text
            if raw is not None:
                yield node.type, raw, node.start_point.row + 1
            continue
        pending.extend(reversed(node.children))


def _token_fingerprint(kind: str, raw: bytes) -> bytes:
    digest = hashlib.blake2b(digest_size=_FINGERPRINT_BYTES)
    digest.update(kind.encode("utf-8"))
    digest.update(b"\0")
    digest.update(raw)
    return digest.digest()


class DuplicateScanner:
    """Incrementally scan sorted in-memory files and retain fingerprints only."""

    def __init__(
        self, limits: DuplicateScanLimits = DEFAULT_DUPLICATE_SCAN_LIMITS
    ) -> None:
        self._limits = limits
        self._files: list[_ScannedFile] = []
        self._window_records = bytearray()
        self._truncation_reasons: set[str] = set()
        self._last_path: str | None = None
        self._source_bytes_parsed = 0
        self._tokens_processed = 0
        self._files_parsed = 0
        self._finished = False
        self._result: DuplicateScanResult | None = None

    @property
    def source_bytes_parsed(self) -> int:
        return self._source_bytes_parsed

    @property
    def tokens_processed(self) -> int:
        return self._tokens_processed

    @property
    def files_parsed(self) -> int:
        return self._files_parsed

    def add_file(
        self,
        path: str,
        kind: FileKind,
        language: LanguageName,
        source_bytes: bytes,
    ) -> None:
        if self._finished:
            raise RuntimeError("Cannot add a file after finish().")
        if not isinstance(source_bytes, bytes):
            raise TypeError("source_bytes must be bytes.")
        if not path:
            raise ValueError("path must not be empty.")
        if self._last_path is not None and path <= self._last_path:
            raise ValueError("Files must be added in strictly ascending path order.")
        if kind not in ("source", "test"):
            raise ValueError("kind must be 'source' or 'test'.")
        if language not in ("python", "javascript", "typescript"):
            raise ValueError("language must be a discovery language value.")
        self._last_path = path

        if (
            self._source_bytes_parsed + len(source_bytes)
            > self._limits.max_source_bytes
        ):
            self._truncation_reasons.add("source_byte_cap")
            return

        self._source_bytes_parsed += len(source_bytes)
        parsed = parse_source(source_bytes, path)
        self._files_parsed += 1
        if parsed.error_count + parsed.missing_count >= 2:
            self._truncation_reasons.add("unusable_file")
            return
        parsed_language = "typescript" if parsed.language == "tsx" else parsed.language
        if parsed_language != language:
            raise ValueError(
                f"Discovered language {language!r} does not match parser language "
                f"{parsed.language!r} for {path!r}."
            )

        kinds = _token_kinds(parsed)
        token_fingerprints = bytearray()
        token_lines = array("I")
        token_count = 0
        remaining_tokens = self._limits.max_total_tokens - self._tokens_processed
        total_token_cap_hit = False
        file_token_cap_hit = False

        for token_kind, token_text, line in _iter_tokens(parsed.tree.root_node, kinds):
            token_count += 1
            if token_count > self._limits.max_tokens_per_file:
                file_token_cap_hit = True
                break
            if token_count > remaining_tokens:
                total_token_cap_hit = True
                continue
            token_fingerprints.extend(_token_fingerprint(token_kind, token_text))
            token_lines.append(line)

        if file_token_cap_hit:
            self._truncation_reasons.add("file_token_cap")
        if total_token_cap_hit:
            self._truncation_reasons.add("total_token_cap")
        if file_token_cap_hit or total_token_cap_hit:
            return

        file_index = len(self._files)
        if file_index > _UINT32_MAX:
            raise ValueError("The duplicate scanner received too many files.")

        window_size = self._limits.minimum_span_tokens
        window_count = max(0, token_count - window_size + 1)
        window_fingerprints = bytearray()
        token_view = memoryview(token_fingerprints)
        for token_index in range(window_count):
            start = token_index * _FINGERPRINT_BYTES
            end = (token_index + window_size) * _FINGERPRINT_BYTES
            digest = hashlib.blake2b(
                token_view[start:end], digest_size=_FINGERPRINT_BYTES
            ).digest()
            window_fingerprints.extend(digest)
            self._window_records.extend(
                _WINDOW_RECORD.pack(
                    int.from_bytes(digest, "big"), file_index, token_index
                )
            )
        token_view.release()

        self._files.append(
            _ScannedFile(
                path=path,
                kind=kind,
                language=language,
                token_lines=token_lines,
                token_fingerprints=token_fingerprints,
                window_fingerprints=window_fingerprints,
                occupied=bytearray(token_count),
            )
        )
        self._tokens_processed += token_count

    def finish(self) -> DuplicateScanResult:
        if self._result is not None:
            return self._result
        if self._finished:
            raise RuntimeError("Duplicate scan was already finalized.")
        self._finished = True

        candidates = self._find_clones()
        candidates_by_location: dict[tuple[int, int], _CloneCandidate] = {}
        for candidate in candidates:
            location = (candidate.file_index, candidate.token_index)
            existing = candidates_by_location.get(location)
            if existing is None or self._peer_key(candidate) < self._peer_key(existing):
                candidates_by_location[location] = candidate

        ranked = sorted(
            candidates_by_location.values(),
            key=self._candidate_sort_key,
        )
        if len(ranked) > self._limits.max_findings:
            self._truncation_reasons.add("finding_cap")
            ranked = ranked[: self._limits.max_findings]

        findings = tuple(self._finding(candidate) for candidate in ranked)
        self._result = DuplicateScanResult(
            findings=findings,
            truncation_reasons=tuple(sorted(self._truncation_reasons)),
        )
        return self._result

    def _find_clones(self) -> list[_CloneCandidate]:
        if not self._window_records:
            return []

        records = [
            self._window_records[offset : offset + _WINDOW_RECORD.size]
            for offset in range(0, len(self._window_records), _WINDOW_RECORD.size)
        ]
        records.sort()
        candidates: list[_CloneCandidate] = []
        window_size = self._limits.minimum_span_tokens
        peer_cache: dict[tuple[int, bytes], tuple[int, int] | None] = {}

        for file_index, scanned_file in enumerate(self._files):
            window_count = len(scanned_file.window_fingerprints) // _FINGERPRINT_BYTES
            for token_index in range(window_count):
                if (
                    scanned_file.occupied.find(
                        b"\x01", token_index, token_index + window_size
                    )
                    != -1
                ):
                    continue
                digest_start = token_index * _FINGERPRINT_BYTES
                digest = bytes(
                    scanned_file.window_fingerprints[
                        digest_start : digest_start + _FINGERPRINT_BYTES
                    ]
                )
                peer = self._first_peer(
                    records,
                    digest,
                    file_index,
                    token_index,
                    peer_cache,
                )
                if peer is None:
                    continue
                peer_file_index, peer_token_index = peer
                peer_file = self._files[peer_file_index]

                max_span = min(
                    len(scanned_file.token_lines) - token_index,
                    len(peer_file.token_lines) - peer_token_index,
                )
                source_occupied = scanned_file.occupied.find(
                    b"\x01", token_index + window_size, len(scanned_file.occupied)
                )
                if source_occupied != -1:
                    max_span = min(max_span, source_occupied - token_index)

                same_file = file_index == peer_file_index
                if same_file:
                    peer_occupied = peer_file.occupied.find(
                        b"\x01",
                        peer_token_index + window_size,
                        len(peer_file.occupied),
                    )
                    if peer_occupied != -1:
                        max_span = min(max_span, peer_occupied - peer_token_index)
                    distance = abs(token_index - peer_token_index)
                    max_span = min(max_span, distance)
                if max_span < window_size:
                    continue

                source_windows = scanned_file.window_fingerprints
                peer_windows = peer_file.window_fingerprints
                max_windows = max_span - window_size + 1
                matching_windows = 1
                while matching_windows < max_windows:
                    source_offset = (
                        token_index + matching_windows
                    ) * _FINGERPRINT_BYTES
                    peer_offset = (
                        peer_token_index + matching_windows
                    ) * _FINGERPRINT_BYTES
                    if (
                        source_windows[
                            source_offset : source_offset + _FINGERPRINT_BYTES
                        ]
                        != peer_windows[peer_offset : peer_offset + _FINGERPRINT_BYTES]
                    ):
                        break
                    matching_windows += 1

                span_tokens = window_size + matching_windows - 1
                candidate = _CloneCandidate(
                    file_index=file_index,
                    token_index=token_index,
                    peer_file_index=peer_file_index,
                    peer_token_index=peer_token_index,
                    span_tokens=span_tokens,
                )
                candidates.append(candidate)
                scanned_file.occupied[token_index : token_index + span_tokens] = (
                    b"\x01" * span_tokens
                )
                if same_file:
                    peer_file.occupied[
                        peer_token_index : peer_token_index + span_tokens
                    ] = b"\x01" * span_tokens
                    candidates.append(
                        _CloneCandidate(
                            file_index=peer_file_index,
                            token_index=peer_token_index,
                            peer_file_index=file_index,
                            peer_token_index=token_index,
                            span_tokens=span_tokens,
                        )
                    )
                    scanned_file.occupied[
                        peer_token_index : peer_token_index + span_tokens
                    ] = b"\x01" * span_tokens

        return candidates

    def _first_peer(
        self,
        records: list[bytes],
        digest: bytes,
        file_index: int,
        token_index: int,
        peer_cache: dict[tuple[int, bytes], tuple[int, int] | None],
    ) -> tuple[int, int] | None:
        key = (file_index, digest)
        if key not in peer_cache:
            peer_cache[key] = self._first_other_file_peer(records, digest, file_index)
        other_file_peer = peer_cache[key]
        if other_file_peer is not None and other_file_peer[0] < file_index:
            return other_file_peer

        group_start = bisect_left(records, digest + b"\0" * 8)
        group_end = bisect_right(records, digest + b"\xff" * 8)
        file_start = bisect_left(
            records,
            digest + struct.pack(">II", file_index, 0),
            group_start,
            group_end,
        )
        file_end = bisect_right(
            records,
            digest + struct.pack(">II", file_index, _UINT32_MAX),
            file_start,
            group_end,
        )

        lower_limit = token_index - self._limits.minimum_span_tokens
        if lower_limit >= 0:
            earlier = self._first_unoccupied_same_file_record(
                records,
                digest,
                file_index,
                file_start,
                file_end,
                lower_limit,
                before=True,
            )
            if earlier is not None:
                return file_index, earlier

        later = self._first_unoccupied_same_file_record(
            records,
            digest,
            file_index,
            file_start,
            file_end,
            token_index + self._limits.minimum_span_tokens,
            before=False,
        )
        if later is not None:
            return file_index, later

        if other_file_peer is None:
            return None
        return other_file_peer

    def _first_other_file_peer(
        self, records: list[bytes], digest: bytes, file_index: int
    ) -> tuple[int, int] | None:
        group_start = bisect_left(records, digest + b"\0" * 8)
        group_end = bisect_right(records, digest + b"\xff" * 8)
        cursor = group_start
        while cursor < group_end:
            _, candidate_file, _ = _WINDOW_RECORD.unpack(records[cursor])
            file = self._files[candidate_file]
            if candidate_file != file_index and (
                file.kind == self._files[file_index].kind
                and file.language == self._files[file_index].language
            ):
                _, peer_file, peer_token_index = _WINDOW_RECORD.unpack(records[cursor])
                return peer_file, peer_token_index
            cursor = bisect_right(
                records,
                digest + struct.pack(">II", candidate_file, _UINT32_MAX),
                cursor,
                group_end,
            )
        return None

    def _first_unoccupied_same_file_record(
        self,
        records: list[bytes],
        digest: bytes,
        file_index: int,
        file_start: int,
        file_end: int,
        token_limit: int,
        *,
        before: bool,
    ) -> int | None:
        scanned_file = self._files[file_index]
        if before:
            cursor = file_start
        else:
            cursor = bisect_left(
                records,
                digest
                + struct.pack(
                    ">II",
                    file_index,
                    token_limit,
                ),
                file_start,
                file_end,
            )

        while cursor < file_end:
            _, _, candidate_index = _WINDOW_RECORD.unpack(records[cursor])
            if before and candidate_index > token_limit:
                return None
            occupied_index = scanned_file.occupied.find(
                b"\x01",
                candidate_index,
                candidate_index + self._limits.minimum_span_tokens,
            )
            if occupied_index == -1:
                return candidate_index
            next_free = scanned_file.occupied.find(b"\0", occupied_index)
            if next_free == -1:
                return None
            cursor = bisect_left(
                records,
                digest + struct.pack(">II", file_index, next_free),
                cursor + 1,
                file_end,
            )
        return None

    @staticmethod
    def _peer_key(
        candidate: _CloneCandidate,
    ) -> tuple[int, int, int]:
        return (
            candidate.peer_file_index,
            candidate.peer_token_index,
            -candidate.span_tokens,
        )

    def _candidate_sort_key(
        self, candidate: _CloneCandidate
    ) -> tuple[int, str, int, int, str, int, int]:
        source_file = self._files[candidate.file_index]
        peer_file = self._files[candidate.peer_file_index]
        source_line = source_file.token_lines[candidate.token_index]
        peer_line = peer_file.token_lines[candidate.peer_token_index]
        return (
            -candidate.span_tokens,
            source_file.path,
            source_line,
            candidate.token_index,
            peer_file.path,
            peer_line,
            candidate.peer_token_index,
        )

    def _finding(self, candidate: _CloneCandidate) -> StaticFinding:
        source_file = self._files[candidate.file_index]
        peer_file = self._files[candidate.peer_file_index]
        line = source_file.token_lines[candidate.token_index]
        peer_line = peer_file.token_lines[candidate.peer_token_index]
        threshold = self._limits.minimum_span_tokens
        return StaticFinding(
            type=FINDING_TYPE_DUPLICATE_CODE,
            severity=_severity(candidate.span_tokens, threshold),
            path=source_file.path,
            line=line,
            message=(
                f"Duplicate code - {candidate.span_tokens} matching tokens "
                f"(minimum {threshold}), also at {peer_file.path}:{peer_line}"
            ),
            measured_value=candidate.span_tokens,
            threshold=threshold,
        )
