"""Generate sanitized .env.example templates from an existing .env file."""

from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse, urlunparse

from envguard.parser import EnvDocument, EnvEntry
from envguard.validator import is_secret_key

PlaceholderStyle = Literal["empty", "hint"]


def _sanitize_url(value: str) -> str | None:
    parsed = urlparse(value)
    if parsed.scheme and parsed.netloc and (parsed.username or parsed.password):
        host_port = parsed.hostname or "localhost"
        if parsed.port:
            host_port = f"{host_port}:{parsed.port}"
        return urlunparse(parsed._replace(netloc=f"user:password@{host_port}"))
    return None


def _format_placeholder(entry: EnvEntry, *, preserve_non_secrets: bool, style: PlaceholderStyle) -> str:
    url_sanitized = _sanitize_url(entry.value)
    if url_sanitized is not None:
        return url_sanitized

    if preserve_non_secrets and not is_secret_key(entry.key):
        if entry.quoted:
            return f"{entry.quoted}{entry.value}{entry.quoted}"
        return entry.value

    if style == "hint":
        return f"your_{entry.key.lower()}_here"
    return ""


def generate_example(
    env_doc: EnvDocument,
    *,
    preserve_non_secrets: bool = False,
    placeholder: PlaceholderStyle = "empty",
) -> str:
    """Render a sanitized .env.example string preserving comments and layout."""
    entries_by_line = {entry.line_no: entry for entry in env_doc.entries}
    output_lines: list[str] = []

    for line_no, raw_line in enumerate(env_doc.raw_lines, start=1):
        entry = entries_by_line.get(line_no)
        if entry is None:
            output_lines.append(raw_line)
            continue

        prefix = "export " if entry.exported else ""
        sanitized_val = _format_placeholder(
            entry,
            preserve_non_secrets=preserve_non_secrets,
            style=placeholder,
        )
        comment_suffix = f"  # {entry.comment}" if entry.comment else ""
        output_lines.append(f"{prefix}{entry.key}={sanitized_val}{comment_suffix}")

    if not output_lines:
        return ""
    return "\n".join(output_lines) + "\n"
