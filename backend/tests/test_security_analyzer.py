"""Focused tests for pure in-memory security checks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

from app.analyzer.parser import parse_source
from app.security import (
    DEFAULT_SECURITY_SCAN_LIMITS,
    SecurityScanLimits,
    SecurityScanner,
)

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _scan(
    source: bytes,
    *,
    path: str = "sample.py",
    kind: str = "source",
    language: str = "python",
    limits: SecurityScanLimits = DEFAULT_SECURITY_SCAN_LIMITS,
):
    scanner = SecurityScanner(limits)
    scanner.add_file(path, kind, language, source)  # type: ignore[arg-type]
    return scanner.finish()


def test_python_secret_contexts_are_found_with_fresh_masked_excerpts() -> None:
    source = b"""\
api_key = "FAKE_ONLY_27Q"
secret: str = "SYNTHETIC_9Z3M"
connect(password="FAKE_VALUE_8R2Q")
settings = {"private_key": "SAMPLE_FAKE_7P4M"}
class Store:
    def open(self):
        self.token = "FAKE_ATTR_6Q3N"
        settings["aws_key"] = "FAKE_SUB_9W2K"
connect(access_key="FAKE_KWARG_4V6H")
"""

    result = _scan(source)

    assert [
        (finding.line, finding.message, finding.masked_excerpt)
        for finding in result.findings
    ] == [
        (1, "Hardcoded Secret - api_key", 'api_key = "[REDACTED]"'),
        (2, "Hardcoded Secret - secret", 'secret = "[REDACTED]"'),
        (3, "Hardcoded Secret - password", 'password = "[REDACTED]"'),
        (4, "Hardcoded Secret - private_key", 'private_key = "[REDACTED]"'),
        (7, "Hardcoded Secret - token", 'token = "[REDACTED]"'),
        (8, "Hardcoded Secret - aws_key", 'aws_key = "[REDACTED]"'),
        (9, "Hardcoded Secret - access_key", 'access_key = "[REDACTED]"'),
    ]
    assert all(finding.type == "hardcoded_secret" for finding in result.findings)
    assert all(finding.severity == "HIGH" for finding in result.findings)
    assert result.truncation_reasons == ()


@pytest.mark.parametrize(
    ("path", "language", "source", "expected_names"),
    [
        (
            "sample.js",
            "javascript",
            b"""\
const apiKey = "FAKE_JS_KEY_8R2Q";
account.accessToken = "FAKE_JS_TOKEN_6Q3N";
const config = {"private_key": "FAKE_JS_OBJ_7P4M"};
class Store { password = "FAKE_JS_FIELD_9W2K"; }
settings["aws_key"] = "FAKE_JS_SUB_3V5H";
""",
            ["apiKey", "accessToken", "private_key", "password", "aws_key"],
        ),
        (
            "sample.tsx",
            "typescript",
            b"""\
const apiKey = "FAKE_TSX_KEY_8R2Q";
class Store { accessKey: string = "FAKE_TSX_FIELD_6Q3N"; }
settings["private_key"] = "FAKE_TSX_SUB_3V5H";
""",
            ["apiKey", "accessKey", "private_key"],
        ),
    ],
)
def test_javascript_typescript_and_tsx_secret_contexts(
    path: str, language: str, source: bytes, expected_names: list[str]
) -> None:
    result = _scan(source, path=path, language=language)

    assert [finding.message for finding in result.findings] == [
        f"Hardcoded Secret - {name}" for name in expected_names
    ]
    assert all(finding.masked_excerpt is not None for finding in result.findings)


def test_secret_name_boundaries_and_explicit_lookalikes() -> None:
    source = b"""\
sort_key = "FAKE_SORT_VALUE_8Q2M"
primary_key = "FAKE_PRIMARY_7R3N"
cache_key = "FAKE_CACHE_VALUE_4V6H"
keyCode = "FAKE_KEYCODE_9W2K"
tokenizer = "FAKE_TOKENIZER_3M7P"
monkey = "FAKE_MONKEY_VALUE_6H2Q"
key_name = "FAKE_KEY_NAME_8R5V"
password_field = "FAKE_PASSWORD_FIELD_2P8N"
token_url = "FAKE_TOKEN_URL_5K9M"
key = "FAKE_BARE_KEY_4Q7N"
apiKey = "FAKE_API_KEY_6W3R"
secretKey = "FAKE_SECRET_KEY_7P4M"
privateKey = "FAKE_PRIVATE_KEY_9H2V"
accessKey = "FAKE_ACCESS_KEY_3R8K"
authKey = "FAKE_AUTH_KEY_5M7Q"
AWSKey = "FAKE_AWS_KEY_4N6P"
"""

    result = _scan(source)

    assert [finding.message for finding in result.findings] == [
        "Hardcoded Secret - apiKey",
        "Hardcoded Secret - secretKey",
        "Hardcoded Secret - privateKey",
        "Hardcoded Secret - accessKey",
        "Hardcoded Secret - authKey",
        "Hardcoded Secret - AWSKey",
    ]


@pytest.mark.parametrize(
    "source",
    [
        b'private_key = "PRIVATE-KEY"\n',
        b'api_key = "CHANGE_ME"\n',
        b'api_key = "placeholder"\n',
        b'api_key = "YOUR_API_KEY_EXAMPLE"\n',
        b'api_key = "your-custom-value"\n',
        b'api_key = "FAKE_VALUE_here"\n',
        b'api_key = "FAKE-VALUE-here"\n',
        b'api_key = "<FAKE_VALUE_8Q2M>"\n',
        b'api_key = "{{FAKE_VALUE_8Q2M}}"\n',
        b'api_key = "${FAKE_VALUE_8Q2M}"\n',
        b'api_key = "%(password)s"\n',
        b'api_key = "%s%s%s%s"\n',
        b'api_key = "FAKE VALUE 8Q2M"\n',
        b'api_key = "https://example.com/FAKE_VALUE"\n',
        b'api_key = "ZZZZZZZZ"\n',
        b'api_key = "x"\n',
        b'api_key = os.getenv("API_KEY")\n',
        b'api_key = os.environ["API_KEY"]\n',
        b'api_key = os.environ.get("API_KEY")\n',
    ],
)
def test_secret_placeholder_and_nonliteral_values_are_skipped(source: bytes) -> None:
    assert _scan(source).findings == ()


def test_secret_value_substrings_are_absent_from_every_output_field_and_repr() -> None:
    values = (b"FAKE_ONLY_27Q", b"SYNTHETIC_9Z3M")
    source = b'{"api_key": "FAKE_ONLY_27Q", "password": "SYNTHETIC_9Z3M"}\n'
    result = _scan(source)
    scanner = SecurityScanner()
    scanner.add_file("sample.py", "source", "python", source)

    assert len(result.findings) == 2
    rendered = repr(result.findings)
    assert tuple(item.name for item in fields(result.findings[0])) == (
        "type",
        "severity",
        "path",
        "line",
        "message",
        "masked_excerpt",
    )
    for finding in result.findings:
        rendered_fields = " ".join(
            repr(getattr(finding, item.name)) for item in fields(finding)
        )
        for value in values:
            for start in range(len(value) - 3):
                substring = value[start : start + 4].decode("ascii")
                assert substring not in rendered_fields
                assert substring not in repr(finding)
                assert substring not in rendered
                assert substring not in repr(scanner)
    assert [finding.message for finding in result.findings] == [
        "Hardcoded Secret - api_key",
        "Hardcoded Secret - password",
    ]


def test_exception_text_never_contains_source_literal() -> None:
    value = b"FAKE_ONLY_27Q"
    scanner = SecurityScanner()

    with pytest.raises(ValueError) as captured:
        scanner.add_file("sample.txt", "source", "python", value)

    for start in range(len(value) - 3):
        substring = value[start : start + 4].decode("ascii")
        assert substring not in str(captured.value)
        assert substring not in repr(captured.value)


def test_secret_mask_sanitizes_and_caps_the_target_name() -> None:
    source = (
        b'{"api\\nkey": "FAKE_ONLY_27Q", "'
        + b"a" * 60
        + b'_password": "FAKE_LONG_NAME_7R3N"}\n'
    )

    result = _scan(source)

    assert len(result.findings) == 2
    by_message = {finding.message: finding for finding in result.findings}
    api_finding = by_message["Hardcoded Secret - api_key"]
    long_finding = next(
        finding
        for finding in result.findings
        if finding.message != "Hardcoded Secret - api_key"
    )
    assert api_finding.masked_excerpt == 'api_key = "[REDACTED]"'
    assert "\n" not in api_finding.message
    assert len(long_finding.message.removeprefix("Hardcoded Secret - ")) == 48


def test_secret_comments_docstrings_and_nonplain_literals_are_ignored() -> None:
    python_source = b'''\
# api_key = "FAKE_COMMENT_8Q2M"
"""password = "FAKE_DOCSTRING_7R3N" """
api_key = f"FAKE_INTERPOLATED_{suffix}"
access_key = b"FAKE_BYTES_4V6H"
secret = "FAKE_PART_" "FAKE_JOINED_8P2M"
'''
    javascript_source = b"""\
const apiKey = `FAKE_INTERPOLATED_${suffix}`;
const accessKey = "FAKE_PART_" + suffix;
"""

    assert _scan(python_source).findings == ()
    assert (
        _scan(
            javascript_source,
            path="sample.js",
            language="javascript",
        ).findings
        == ()
    )


def test_environment_member_lookups_are_skipped_without_special_cases() -> None:
    source = b"""\
const apiKey = process.env.API_KEY;
const secret = process.env["SECRET"];
const token = import.meta.env.VITE_TOKEN;
"""

    assert _scan(source, path="sample.js", language="javascript").findings == ()


def test_tuple_and_destructuring_targets_are_skipped() -> None:
    python_result = _scan(
        b'(api_key, password) = ("FAKE_VALUE_8Q2M", "FAKE_VALUE_7R3N")\n'
    )
    javascript_result = _scan(
        b"const { token } = source;\n",
        path="sample.js",
        language="javascript",
    )

    assert python_result.findings == ()
    assert javascript_result.findings == ()


def test_secret_test_file_severity_is_low_and_unsafe_test_severity_stays_medium() -> (
    None
):
    result = _scan(
        b'api_key = "FAKE_ONLY_27Q"\neval(payload)\n',
        kind="test",
    )

    assert [(finding.type, finding.severity) for finding in result.findings] == [
        ("hardcoded_secret", "LOW"),
        ("unsafe_function_usage", "MEDIUM"),
    ]


def test_unsafe_python_patterns_and_yaml_loader_exclusions() -> None:
    source = b"""\
eval(payload)
exec(payload)
pickle.load(handle)
pickle.loads(payload)
subprocess.run(command, shell=True)
subprocess.Popen(command, shell=True)
subprocess.call(command, shell=True)
subprocess.check_call(command, shell=True)
subprocess.check_output(command, shell=True)
subprocess.run(command, shell=False)
subprocess.run(command, shell=enabled)
yaml.load(data)
yaml.load(data, Loader=yaml.FullLoader)
yaml.load(data, Loader=yaml.SafeLoader)
yaml.load(data, Loader=SafeLoader)
yaml.load(data, Loader=CSafeLoader)
yaml.load(data, yaml.CSafeLoader)
yaml.load(data, Loader=FullLoader)
"""

    result = _scan(source)

    assert [finding.message for finding in result.findings] == [
        "Unsafe Function Usage - eval",
        "Unsafe Function Usage - exec",
        "Unsafe Function Usage - pickle.load",
        "Unsafe Function Usage - pickle.loads",
        "Unsafe Function Usage - subprocess.run(shell=True)",
        "Unsafe Function Usage - subprocess.Popen(shell=True)",
        "Unsafe Function Usage - subprocess.call(shell=True)",
        "Unsafe Function Usage - subprocess.check_call(shell=True)",
        "Unsafe Function Usage - subprocess.check_output(shell=True)",
        "Unsafe Function Usage - yaml.load",
        "Unsafe Function Usage - yaml.load",
        "Unsafe Function Usage - yaml.load",
    ]
    assert all(finding.type == "unsafe_function_usage" for finding in result.findings)
    assert all(finding.severity == "MEDIUM" for finding in result.findings)
    assert all(finding.masked_excerpt is None for finding in result.findings)


def test_unsafe_js_ts_and_tsx_patterns_with_exact_literal_exclusions() -> None:
    source = b"""\
eval(input);
new Function(code);
element.innerHTML = source;
element.innerHTML = "<p>safe</p>";
element.innerHTML = ("<p>parenthesized safe</p>");
element.innerHTML = `static`;
element.innerHTML = `prefix ${source}`;
element["innerHTML"] = source;
element.innerHTML += dynamic;
element.innerHTML += "<p>safe addition</p>";
child_process.exec("echo " + value);
child_process.exec(("echo " + value));
child_process.exec(`echo ${value}`);
child_process.exec((`echo ${value}`));
child_process.exec("static command");
const props = { dangerouslySetInnerHTML: config };
const view = <div dangerouslySetInnerHTML={{__html: config}} />;
"""

    result = _scan(source, path="sample.tsx", language="typescript")

    assert [finding.message for finding in result.findings] == [
        "Unsafe Function Usage - eval",
        "Unsafe Function Usage - Function constructor",
        "Unsafe Function Usage - innerHTML",
        "Unsafe Function Usage - innerHTML",
        "Unsafe Function Usage - innerHTML",
        "Unsafe Function Usage - innerHTML",
        "Unsafe Function Usage - child_process.exec",
        "Unsafe Function Usage - child_process.exec",
        "Unsafe Function Usage - child_process.exec",
        "Unsafe Function Usage - child_process.exec",
        "Unsafe Function Usage - dangerouslySetInnerHTML",
        "Unsafe Function Usage - dangerouslySetInnerHTML",
    ]


def test_direct_syntax_scanner_documents_alias_false_negatives() -> None:
    source = b"""\
import pickle as p
from pickle import loads as decode
import subprocess as sp
p.loads(data)
decode(data)
sp.run(command, shell=True)
child_process_alias.exec("echo " + value)
"""

    assert _scan(source).findings == ()


def test_scanner_parses_once_for_both_detectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.security.scanner as scanner_module

    original = scanner_module.parse_source
    parse_count = 0

    def counted_parse(source: bytes, file_name: str):
        nonlocal parse_count
        parse_count += 1
        return original(source, file_name)

    monkeypatch.setattr(scanner_module, "parse_source", counted_parse)
    result = _scan(b'api_key = "FAKE_ONLY_27Q"\neval(payload)\n')

    assert len(result.findings) == 2
    assert parse_count == 1


def test_findings_cap_prioritizes_high_severity_then_final_order() -> None:
    source = b"eval(payload)\n" + b"".join(
        f'api_key = "FAKE_VALUE_{index:03d}"\n'.encode() for index in range(101)
    )
    limits = SecurityScanLimits(max_findings_per_file=100, max_findings_total=1_000)

    result = _scan(source, limits=limits)

    assert len(result.findings) == 100
    assert all(finding.severity == "HIGH" for finding in result.findings)
    assert result.findings[0].line == 2
    assert result.findings[-1].line == 101
    assert result.truncation_reasons == ("file_finding_cap",)


def test_total_finding_cap_is_first_come_and_reports_reason() -> None:
    limits = SecurityScanLimits(max_findings_per_file=2, max_findings_total=3)
    scanner = SecurityScanner(limits)
    scanner.add_file(
        "a.py",
        "source",
        "python",
        b'api_key = "FAKE_VALUE_8Q2M"\npassword = "FAKE_VALUE_7R3N"\n',
    )
    scanner.add_file(
        "b.py",
        "source",
        "python",
        b'api_key = "FAKE_VALUE_6P4H"\npassword = "FAKE_VALUE_5N8V"\n',
    )

    result = scanner.finish()

    assert [(finding.path, finding.message) for finding in result.findings] == [
        ("a.py", "Hardcoded Secret - api_key"),
        ("a.py", "Hardcoded Secret - password"),
        ("b.py", "Hardcoded Secret - api_key"),
    ]
    assert result.truncation_reasons == ("finding_cap",)


def test_findings_are_globally_sorted_by_path_then_line() -> None:
    scanner = SecurityScanner()
    scanner.add_file("a.py", "source", "python", b"\neval(payload)\n")
    scanner.add_file(
        "b.py",
        "source",
        "python",
        b"exec(payload)\n",
    )

    result = scanner.finish()

    assert [(finding.path, finding.line) for finding in result.findings] == [
        ("a.py", 2),
        ("b.py", 1),
    ]


def test_unusable_files_are_skipped_with_informational_reason() -> None:
    source = b"".join(b"def f(:\n    pass\n" for _ in range(10))

    result = _scan(source)

    parsed = parse_source(source, "sample.py")
    assert parsed.error_count + parsed.missing_count >= 2
    assert result.findings == ()
    assert result.truncation_reasons == ("unusable_file",)


def test_deep_nesting_does_not_use_python_recursion() -> None:
    depth = 1_000
    source = b"api_key = " + b"(" * depth + b'"FAKE_ONLY_27Q"' + b")" * depth + b"\n"

    result = _scan(source)

    assert result.findings == ()
    assert result.truncation_reasons == ()


def test_scanner_requires_ascending_paths_and_finish_is_idempotent() -> None:
    scanner = SecurityScanner()
    scanner.add_file("b.py", "source", "python", b"value = 1\n")
    with pytest.raises(ValueError, match="ascending path order"):
        scanner.add_file("a.py", "source", "python", b"value = 1\n")

    first = scanner.finish()

    assert scanner.finish() is first
    with pytest.raises(RuntimeError, match="after finish"):
        scanner.add_file("c.py", "source", "python", b"value = 1\n")


def test_invalid_scan_limits_reject_booleans_and_nonpositive_values() -> None:
    with pytest.raises(ValueError, match="positive integer"):
        SecurityScanLimits(max_findings_per_file=True)
    with pytest.raises(ValueError, match="positive integer"):
        SecurityScanLimits(max_findings_total=0)


def test_security_findings_are_immutable() -> None:
    finding = _scan(b'api_key = "FAKE_ONLY_27Q"\n').findings[0]

    with pytest.raises(FrozenInstanceError):
        finding.line = 2  # type: ignore[misc]


def test_security_import_does_not_load_app_config() -> None:
    code = "import sys; import app.security; assert 'app.config' not in sys.modules"
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND_ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_security_output_is_independent_of_python_hash_seed() -> None:
    code = """
import json
from app.security import SecurityScanner
scanner = SecurityScanner()
scanner.add_file(
    "a.py",
    "source",
    "python",
    b'api_key = "FAKE_ONLY_27Q"\\neval(payload)\\n',
)
scanner.add_file("b.py", "test", "python", b'password = "SYNTHETIC_9Z3M"\\n')
result = scanner.finish()
print(json.dumps({
    "findings": [
        [
            item.type, item.severity, item.path, item.line,
            item.message, item.masked_excerpt,
        ]
        for item in result.findings
    ],
    "reasons": result.truncation_reasons,
}, sort_keys=True))
"""
    outputs = []
    for seed in ("1", "2"):
        environment = os.environ.copy()
        environment["PYTHONHASHSEED"] = seed
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=BACKEND_ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        outputs.append(completed.stdout)

    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0])["reasons"] == []


def test_tree_sitter_shapes_used_by_scanner_match_sample_grammar() -> None:
    samples = {
        "sample.py": b"""\
api_key = "FAKE_ONLY_27Q"
api_key: str = "FAKE_VALUE_8Q2M"
send(token="FAKE_VALUE_7R3N")
settings["private_key"] = "FAKE_VALUE_6P4H"
config = {"access_key": "FAKE_VALUE_3N8V"}
""",
        "sample.ts": b"""\
const apiKey = "FAKE_VALUE_8Q2M";
class C { private accessKey: string = "FAKE_VALUE_7R3N"; }
settings["private_key"] = "FAKE_VALUE_6P4H";
""",
        "sample.tsx": b"""\
const view = <div dangerouslySetInnerHTML={{__html: value}} />;
""",
    }

    expected_shapes = {
        "sample.py": (
            "assignment left: (identifier) right: (string",
            "keyword_argument name: (identifier) value: (string",
            "subscript value: (identifier) subscript: (string",
            "pair key: (string",
        ),
        "sample.ts": (
            "variable_declarator name: (identifier) value: (string",
            "public_field_definition",
            "subscript_expression object: (identifier) index: (string",
        ),
        "sample.tsx": ("jsx_attribute",),
    }

    for path, source in samples.items():
        parsed = parse_source(source, path)
        expression = str(parsed.tree.root_node)
        assert parsed.error_count == 0
        assert parsed.missing_count == 0
        for expected in expected_shapes[path]:
            assert expected in expression
        if path == "sample.tsx":
            pending = [parsed.tree.root_node]
            found = False
            while pending:
                node = pending.pop()
                pending.extend(node.children)
                if (
                    node.type == "property_identifier"
                    and node.text == b"dangerouslySetInnerHTML"
                    and node.parent is not None
                    and node.parent.type == "jsx_attribute"
                ):
                    found = True
                    break
            assert found
