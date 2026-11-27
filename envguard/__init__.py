"""Zero-dependency .env validator, linter, safe differ, and example generator."""

from envguard.diff import DiffItem, diff_documents, mask_value
from envguard.example import generate_example
from envguard.parser import EnvDocument, EnvEntry, ParseIssue, parse_env_file, parse_env_text
from envguard.validator import CheckReport, Finding, check_against_example, scan_document

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "CheckReport",
    "DiffItem",
    "EnvDocument",
    "EnvEntry",
    "Finding",
    "ParseIssue",
    "check_against_example",
    "diff_documents",
    "generate_example",
    "mask_value",
    "parse_env_file",
    "parse_env_text",
    "scan_document",
]
