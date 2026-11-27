"""Secret-safe comparison between two .env documents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse, urlunparse

from envguard.parser import EnvDocument
from envguard.validator import is_secret_key

DiffStatus = Literal["added", "removed", "changed", "unchanged"]


@dataclass(frozen=True)
class DiffItem:
    """Difference record for a single environment key."""

    key: str
    status: DiffStatus
    left_value: str | None
    right_value: str | None


def _mask_url_credentials(value: str) -> str | None:
    parsed = urlparse(value)
    if parsed.scheme and parsed.netloc and (parsed.username or parsed.password):
        host_port = parsed.hostname or ""
        if parsed.port:
            host_port = f"{host_port}:{parsed.port}"
        masked_netloc = f"****:****@{host_port}" if parsed.password else f"****@{host_port}"
        return urlunparse(parsed._replace(netloc=masked_netloc))
    return None


def mask_value(key: str, value: str | None, *, reveal: bool = False, mask_all: bool = False) -> str | None:
    """Mask sensitive values unless reveal=True."""
    if value is None:
        return None
    if reveal:
        return value
    if value == "":
        return '""'

    url_masked = _mask_url_credentials(value)
    if url_masked is not None:
        return url_masked

    if mask_all or is_secret_key(key):
        if len(value) <= 6:
            return "****"
        return f"{value[:2]}****{value[-2:]} (len={len(value)})"
    return value


def diff_documents(
    left_doc: EnvDocument,
    right_doc: EnvDocument,
    *,
    reveal: bool = False,
    mask_all: bool = False,
    include_unchanged: bool = False,
) -> list[DiffItem]:
    """Compare two EnvDocuments and mask secret values by default."""
    left_map = left_doc.as_dict
    right_map = right_doc.as_dict
    all_keys = sorted(set(left_map) | set(right_map))
    items: list[DiffItem] = []

    for key in all_keys:
        in_left = key in left_map
        in_right = key in right_map
        left_raw = left_map.get(key)
        right_raw = right_map.get(key)

        if not in_left and in_right:
            status: DiffStatus = "added"
        elif in_left and not in_right:
            status = "removed"
        elif left_raw != right_raw:
            status = "changed"
        else:
            status = "unchanged"

        if status == "unchanged" and not include_unchanged:
            continue

        items.append(
            DiffItem(
                key=key,
                status=status,
                left_value=mask_value(key, left_raw, reveal=reveal, mask_all=mask_all),
                right_value=mask_value(key, right_raw, reveal=reveal, mask_all=mask_all),
            )
        )

    return items
