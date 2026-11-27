"""Strict yet practical .env parser preserving line metadata and annotations."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ANNOTATION_TYPE_RE = re.compile(r"@type\s+([^\s#]+)")
EXPORT_PREFIX_RE = re.compile(r"^export\s+")

DOUBLE_QUOTE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "\\": "\\",
}


@dataclass(frozen=True)
class EnvAnnotations:
    """Metadata annotations parsed from comments immediately above an entry."""

    type_hint: str | None = None
    optional: bool = False
    non_empty: bool = False


@dataclass(frozen=True)
class EnvEntry:
    """A parsed key/value entry in a .env file."""

    key: str
    value: str
    line_no: int
    raw_line: str
    quoted: str | None = None
    exported: bool = False
    comment: str | None = None
    has_trailing_whitespace: bool = False
    has_unquoted_spaces: bool = False
    annotations: EnvAnnotations = field(default_factory=EnvAnnotations)


@dataclass(frozen=True)
class ParseIssue:
    """A syntax issue encountered while parsing a .env file."""

    line_no: int
    message: str
    raw_line: str


@dataclass
class EnvDocument:
    """Structured representation of a parsed .env file."""

    path: str | None
    entries: list[EnvEntry]
    duplicates: dict[str, list[int]]
    issues: list[ParseIssue]
    raw_lines: list[str]

    @property
    def as_dict(self) -> dict[str, str]:
        """Return key/value mapping using last-definition-wins semantics."""
        return {entry.key: entry.value for entry in self.entries}

    @property
    def by_key(self) -> dict[str, EnvEntry]:
        """Return entry mapping using last-definition-wins semantics."""
        return {entry.key: entry for entry in self.entries}


def _parse_annotations(comment_lines: list[str]) -> EnvAnnotations:
    if not comment_lines:
        return EnvAnnotations()
    joined = "\n".join(comment_lines)
    type_match = ANNOTATION_TYPE_RE.search(joined)
    return EnvAnnotations(
        type_hint=type_match.group(1) if type_match else None,
        optional="@optional" in joined,
        non_empty="@nonempty" in joined,
    )


def _parse_double_quoted(raw_val: str) -> tuple[str, str | None, str | None]:
    """Parse double-quoted value returning (value, inline_comment, error)."""
    chars: list[str] = []
    i = 1
    n = len(raw_val)
    while i < n:
        ch = raw_val[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw_val[i + 1]
            chars.append(DOUBLE_QUOTE_ESCAPES.get(nxt, "\\" + nxt))
            i += 2
            continue
        if ch == '"':
            rest = raw_val[i + 1 :].strip()
            if not rest:
                return "".join(chars), None, None
            if rest.startswith("#"):
                return "".join(chars), rest[1:].strip(), None
            return "".join(chars), None, "Unexpected trailing characters after closing quote"
        chars.append(ch)
        i += 1
    return "".join(chars), None, "Unterminated double-quoted value"


def _parse_single_quoted(raw_val: str) -> tuple[str, str | None, str | None]:
    """Parse single-quoted literal value returning (value, inline_comment, error)."""
    end_idx = raw_val.find("'", 1)
    if end_idx == -1:
        return raw_val[1:], None, "Unterminated single-quoted value"
    value = raw_val[1:end_idx]
    rest = raw_val[end_idx + 1 :].strip()
    if not rest:
        return value, None, None
    if rest.startswith("#"):
        return value, rest[1:].strip(), None
    return value, None, "Unexpected trailing characters after closing quote"


def _split_unquoted_comment(raw_val: str) -> tuple[str, str | None]:
    """Split an unquoted value from an inline `# comment` preceded by whitespace."""
    for idx, ch in enumerate(raw_val):
        if ch == "#" and (idx == 0 or raw_val[idx - 1].isspace()):
            return raw_val[:idx], raw_val[idx + 1 :].strip()
    return raw_val, None


def _parse_value(raw_val: str) -> tuple[str, str | None, str | None, bool, bool, str | None]:
    """Parse value portion after '='.

    Returns:
        (value, quoted_char, inline_comment, has_trailing_ws, has_unquoted_spaces, error)
    """
    stripped_leading = raw_val.lstrip()
    if stripped_leading.startswith('"'):
        value, comment, err = _parse_double_quoted(stripped_leading)
        return value, '"', comment, False, False, err
    if stripped_leading.startswith("'"):
        value, comment, err = _parse_single_quoted(stripped_leading)
        return value, "'", comment, False, False, err

    value_part, comment = _split_unquoted_comment(raw_val)
    has_trailing_ws = bool(value_part) and value_part != value_part.rstrip() and bool(value_part.strip())
    cleaned = value_part.strip()
    has_unquoted_spaces = any(ch.isspace() for ch in cleaned)
    return cleaned, None, comment, has_trailing_ws, has_unquoted_spaces, None


def parse_env_text(text: str, path: str | None = None) -> EnvDocument:
    """Parse .env file text into an EnvDocument."""
    raw_lines = text.splitlines()
    entries: list[EnvEntry] = []
    issues: list[ParseIssue] = []
    seen_lines: dict[str, list[int]] = {}
    pending_comments: list[str] = []

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            pending_comments.clear()
            continue
        if stripped.startswith("#"):
            pending_comments.append(stripped[1:].strip())
            continue

        exported = False
        work = raw_line.lstrip()
        if EXPORT_PREFIX_RE.match(work):
            exported = True
            work = EXPORT_PREFIX_RE.sub("", work, count=1)

        if "=" not in work:
            issues.append(ParseIssue(idx, "Missing '=' separator", raw_line))
            pending_comments.clear()
            continue

        raw_key, raw_val = work.split("=", 1)
        key = raw_key.strip()
        if not key or not KEY_PATTERN.match(key):
            issues.append(ParseIssue(idx, f"Invalid variable name '{key}'", raw_line))
            pending_comments.clear()
            continue

        value, quoted, comment, has_trailing_ws, has_unquoted_spaces, val_err = _parse_value(raw_val)
        if val_err:
            issues.append(ParseIssue(idx, val_err, raw_line))

        annotations = _parse_annotations(pending_comments)
        pending_comments.clear()

        seen_lines.setdefault(key, []).append(idx)
        entries.append(
            EnvEntry(
                key=key,
                value=value,
                line_no=idx,
                raw_line=raw_line,
                quoted=quoted,
                exported=exported,
                comment=comment,
                has_trailing_whitespace=has_trailing_ws,
                has_unquoted_spaces=has_unquoted_spaces,
                annotations=annotations,
            )
        )

    duplicates = {k: lines for k, lines in seen_lines.items() if len(lines) > 1}
    return EnvDocument(
        path=path,
        entries=entries,
        duplicates=duplicates,
        issues=issues,
        raw_lines=raw_lines,
    )


def parse_env_file(path: str | Path) -> EnvDocument:
    """Read and parse a .env file from disk."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    return parse_env_text(text, path=str(file_path))
