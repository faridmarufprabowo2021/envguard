"""Validation and linting rules for .env documents."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
from typing import Callable, Literal
from urllib.parse import urlparse

from envguard.parser import EnvDocument, EnvEntry

Severity = Literal["error", "warning", "info"]

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ENUM_RE = re.compile(r"^enum\((.+)\)$")
SECRET_KEY_RE = re.compile(
    r"(SECRET|TOKEN|API_?KEY|PRIVATE_?KEY|PASSWORD|PASSWD|PWD|AUTH_?KEY|SIGNING_?KEY|CLIENT_?SECRET)",
    re.IGNORECASE,
)
NON_SECRET_SUFFIX_RE = re.compile(
    r"_(ENABLED|ENABLE|DISABLED|HEADER|PATH|FILE|DIR|TTL|EXPIRE|EXPIRY|TIMEOUT|ALGO|ALGORITHM|NAME|MODE)$",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"^(changeme|change[-_]?me|replace[-_]?me|todo|xxx+|example|dummy|placeholder|your[_-].+|insert[_-].+|<.+>)$",
    re.IGNORECASE,
)
WEAK_LITERALS = {"1234", "12345", "123456", "password", "secret", "admin", "test", "qwerty"}
BOOL_VALUES = {"true", "false", "1", "0", "yes", "no", "on", "off"}
PROD_ENV_KEYS = ("NODE_ENV", "APP_ENV", "ENV", "ENVIRONMENT", "FLASK_ENV", "RAILS_ENV")
PROD_VALUES = {"production", "prod"}


@dataclass(frozen=True)
class Finding:
    """A single validation or lint finding."""

    severity: Severity
    code: str
    message: str
    key: str | None = None
    line_no: int | None = None


@dataclass
class CheckReport:
    """Aggregated validation or scan results."""

    findings: list[Finding]

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    def is_clean(self, strict: bool = False) -> bool:
        if self.errors:
            return False
        if strict and self.warnings:
            return False
        return True

    def summary(self) -> dict[str, int]:
        return {
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "total": len(self.findings),
        }


def _validate_int(value: str) -> str | None:
    try:
        int(value)
        return None
    except ValueError:
        return f"expected integer, got '{value}'"


def _validate_float(value: str) -> str | None:
    try:
        parsed = float(value)
    except ValueError:
        return f"expected float, got '{value}'"
    if not math.isfinite(parsed):
        return f"expected finite float, got '{value}'"
    return None


def _validate_bool(value: str) -> str | None:
    if value.lower() not in BOOL_VALUES:
        return f"expected boolean (true/false/1/0/yes/no), got '{value}'"
    return None


def _validate_port(value: str) -> str | None:
    try:
        port = int(value)
    except ValueError:
        return f"expected port number (1-65535), got '{value}'"
    if not 1 <= port <= 65535:
        return f"port {port} out of valid range 1-65535"
    return None


def _validate_url(value: str) -> str | None:
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return f"expected valid URL with scheme and host, got '{value}'"
    return None


def _validate_email(value: str) -> str | None:
    if not EMAIL_RE.match(value):
        return f"expected valid email address, got '{value}'"
    return None


def _validate_json(value: str) -> str | None:
    try:
        json.loads(value)
        return None
    except json.JSONDecodeError as exc:
        return f"expected valid JSON ({exc.msg})"


TYPE_VALIDATORS: dict[str, Callable[[str], str | None]] = {
    "int": _validate_int,
    "integer": _validate_int,
    "float": _validate_float,
    "number": _validate_float,
    "bool": _validate_bool,
    "boolean": _validate_bool,
    "port": _validate_port,
    "url": _validate_url,
    "uri": _validate_url,
    "email": _validate_email,
    "json": _validate_json,
    "str": lambda _v: None,
    "string": lambda _v: None,
}


def validate_typed_value(value: str, type_hint: str) -> str | None:
    """Validate a value against a named type hint or enum(...) specification."""
    normalized = type_hint.strip().lower()
    enum_match = ENUM_RE.match(normalized)
    if enum_match:
        allowed = [item.strip() for item in enum_match.group(1).split(",") if item.strip()]
        if value.lower() not in allowed and value not in allowed:
            return f"expected one of [{', '.join(allowed)}], got '{value}'"
        return None

    validator = TYPE_VALIDATORS.get(normalized)
    if validator is None:
        return None
    return validator(value)


def load_schema(schema_path: str | Path) -> dict[str, dict]:
    """Load a JSON schema mapping variable names to rule objects."""
    raw = json.loads(Path(schema_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Schema JSON root must be an object mapping variable names to rule dicts")
    return raw


def _append_parse_and_duplicate_findings(doc: EnvDocument, findings: list[Finding]) -> None:
    for issue in doc.issues:
        findings.append(
            Finding(
                severity="error",
                code="PARSE_ERROR",
                message=issue.message,
                line_no=issue.line_no,
            )
        )
    for key, lines in doc.duplicates.items():
        line_str = ", ".join(str(n) for n in lines)
        findings.append(
            Finding(
                severity="warning",
                code="DUPLICATE_KEY",
                key=key,
                line_no=lines[-1],
                message=f"Variable '{key}' is defined multiple times (lines {line_str})",
            )
        )


def check_against_example(
    env_doc: EnvDocument,
    example_doc: EnvDocument | None = None,
    *,
    schema: dict[str, dict] | None = None,
    allow_extra: bool = False,
    check_types: bool = True,
) -> CheckReport:
    """Validate an EnvDocument against an example .env and/or JSON schema."""
    findings: list[Finding] = []
    _append_parse_and_duplicate_findings(env_doc, findings)

    env_map = env_doc.by_key
    expected_rules: dict[str, dict] = {}

    if example_doc is not None:
        for entry in example_doc.entries:
            expected_rules[entry.key] = {
                "required": not entry.annotations.optional,
                "non_empty": entry.annotations.non_empty,
                "type": entry.annotations.type_hint,
            }

    if schema is not None:
        for key, rule in schema.items():
            if not isinstance(rule, dict):
                continue
            existing = expected_rules.get(key, {})
            expected_rules[key] = {
                "required": rule.get("required", existing.get("required", True)),
                "non_empty": rule.get("non_empty", existing.get("non_empty", False)),
                "type": rule.get("type", existing.get("type")),
            }

    for key, rule in expected_rules.items():
        if key not in env_map:
            if rule.get("required", True):
                findings.append(
                    Finding(
                        severity="error",
                        code="MISSING_KEY",
                        key=key,
                        message=f"Required variable '{key}' is missing",
                    )
                )
            continue

        entry = env_map[key]
        if not entry.value:
            severity: Severity = "error" if rule.get("non_empty") else "warning"
            findings.append(
                Finding(
                    severity=severity,
                    code="EMPTY_VALUE",
                    key=key,
                    line_no=entry.line_no,
                    message=f"Variable '{key}' has an empty value",
                )
            )
            continue

        type_hint = rule.get("type") or entry.annotations.type_hint
        if check_types and type_hint:
            err = validate_typed_value(entry.value, type_hint)
            if err:
                findings.append(
                    Finding(
                        severity="error",
                        code="INVALID_TYPE",
                        key=key,
                        line_no=entry.line_no,
                        message=f"Variable '{key}': {err}",
                    )
                )

    if not allow_extra and expected_rules:
        for entry in env_doc.entries:
            if entry.key not in expected_rules:
                findings.append(
                    Finding(
                        severity="warning",
                        code="EXTRA_KEY",
                        key=entry.key,
                        line_no=entry.line_no,
                        message=f"Variable '{entry.key}' is not documented in template/schema",
                    )
                )

    return CheckReport(findings=findings)


def is_secret_key(key: str) -> bool:
    """Return True if a variable name likely stores a credential or secret."""
    if NON_SECRET_SUFFIX_RE.search(key):
        return False
    return bool(SECRET_KEY_RE.search(key))


def _scan_entry(entry: EnvEntry) -> list[Finding]:
    results: list[Finding] = []

    if entry.has_trailing_whitespace:
        results.append(
            Finding(
                severity="warning",
                code="TRAILING_WHITESPACE",
                key=entry.key,
                line_no=entry.line_no,
                message=f"Unquoted variable '{entry.key}' has trailing whitespace",
            )
        )

    if entry.has_unquoted_spaces:
        results.append(
            Finding(
                severity="warning",
                code="UNQUOTED_SPACES",
                key=entry.key,
                line_no=entry.line_no,
                message=f"Variable '{entry.key}' contains spaces without quotes",
            )
        )

    if entry.value:
        if PLACEHOLDER_RE.match(entry.value):
            results.append(
                Finding(
                    severity="warning",
                    code="PLACEHOLDER_VALUE",
                    key=entry.key,
                    line_no=entry.line_no,
                    message=f"Variable '{entry.key}' still uses a placeholder value",
                )
            )
        elif is_secret_key(entry.key) and (
            entry.value.lower() in WEAK_LITERALS or len(entry.value) < 8
        ):
            results.append(
                Finding(
                    severity="warning",
                    code="WEAK_SECRET",
                    key=entry.key,
                    line_no=entry.line_no,
                    message=f"Secret variable '{entry.key}' appears weak or too short",
                )
            )

    if entry.annotations.type_hint and entry.value:
        err = validate_typed_value(entry.value, entry.annotations.type_hint)
        if err:
            results.append(
                Finding(
                    severity="error",
                    code="INVALID_TYPE",
                    key=entry.key,
                    line_no=entry.line_no,
                    message=f"Variable '{entry.key}': {err}",
                )
            )

    return results


def scan_document(env_doc: EnvDocument) -> CheckReport:
    """Lint a standalone .env document for syntax, footguns, and weak secrets."""
    findings: list[Finding] = []
    _append_parse_and_duplicate_findings(env_doc, findings)

    for entry in env_doc.entries:
        findings.extend(_scan_entry(entry))

    env_map = env_doc.by_key
    is_prod = any(
        key in env_map and env_map[key].value.lower() in PROD_VALUES
        for key in PROD_ENV_KEYS
    )
    if is_prod and "DEBUG" in env_map and env_map["DEBUG"].value.lower() in {"true", "1", "yes", "on"}:
        findings.append(
            Finding(
                severity="warning",
                code="DEBUG_IN_PROD",
                key="DEBUG",
                line_no=env_map["DEBUG"].line_no,
                message="DEBUG is enabled while environment is set to production",
            )
        )

    return CheckReport(findings=findings)
