"""Command-line interface for envguard."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Sequence

from envguard import __version__
from envguard.diff import DiffItem, diff_documents
from envguard.example import generate_example
from envguard.parser import parse_env_file
from envguard.validator import CheckReport, check_against_example, load_schema, scan_document


class Colors:
    """ANSI styling helper honoring TTY and NO_COLOR."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def wrap(self, text: str, code: str) -> str:
        if not self.enabled:
            return text
        return f"\033[{code}m{text}\033[0m"

    def red(self, text: str) -> str:
        return self.wrap(text, "31")

    def yellow(self, text: str) -> str:
        return self.wrap(text, "33")

    def green(self, text: str) -> str:
        return self.wrap(text, "32")

    def cyan(self, text: str) -> str:
        return self.wrap(text, "36")

    def dim(self, text: str) -> str:
        return self.wrap(text, "2")


def _use_color(no_color_flag: bool) -> bool:
    if no_color_flag or os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def _format_report_text(report: CheckReport, title: str, colors: Colors) -> str:
    lines: list[str] = [colors.cyan(title)]
    if not report.findings:
        lines.append(colors.green("  ✓ No issues found."))
        return "\n".join(lines)

    for finding in report.findings:
        tag = colors.red("ERROR") if finding.severity == "error" else colors.yellow("WARN ")
        loc = f"line {finding.line_no}" if finding.line_no else "missing"
        lines.append(f"  {tag} [{finding.code}] ({loc}) {finding.message}")

    summary = report.summary()
    lines.append(
        colors.dim(
            f"Summary: {summary['errors']} error(s), {summary['warnings']} warning(s)"
        )
    )
    return "\n".join(lines)


def _format_report_json(report: CheckReport, strict: bool) -> str:
    payload = {
        "ok": report.is_clean(strict=strict),
        "summary": report.summary(),
        "findings": [
            {
                "severity": f.severity,
                "code": f.code,
                "key": f.key,
                "line": f.line_no,
                "message": f.message,
            }
            for f in report.findings
        ],
    }
    return json.dumps(payload, indent=2)


def _format_diff_text(items: list[DiffItem], left_path: str, right_path: str, colors: Colors) -> str:
    lines = [colors.cyan(f"Diff: {left_path} -> {right_path}")]
    if not items:
        lines.append(colors.green("  ✓ No differences found."))
        return "\n".join(lines)

    for item in items:
        if item.status == "added":
            lines.append(colors.green(f"  + {item.key}={item.right_value}"))
        elif item.status == "removed":
            lines.append(colors.red(f"  - {item.key}={item.left_value}"))
        elif item.status == "changed":
            lines.append(colors.yellow(f"  ~ {item.key}: {item.left_value} -> {item.right_value}"))
        else:
            lines.append(colors.dim(f"  = {item.key}={item.right_value}"))
    return "\n".join(lines)


def _handle_check(args: argparse.Namespace, colors: Colors) -> int:
    env_path = Path(args.env)
    if not env_path.is_file():
        print(f"Error: env file not found: {env_path}", file=sys.stderr)
        return 2

    env_doc = parse_env_file(env_path)
    example_target = args.example
    if example_target is None and args.schema is None:
        example_target = ".env.example"

    example_doc = None
    if example_target is not None:
        example_path = Path(example_target)
        if not example_path.is_file():
            print(f"Error: example file not found: {example_path}", file=sys.stderr)
            return 2
        example_doc = parse_env_file(example_path)

    schema = None
    if args.schema:
        schema_path = Path(args.schema)
        if not schema_path.is_file():
            print(f"Error: schema file not found: {schema_path}", file=sys.stderr)
            return 2
        schema = load_schema(schema_path)

    report = check_against_example(
        env_doc,
        example_doc,
        schema=schema,
        allow_extra=args.allow_extra,
        check_types=not args.no_types,
    )

    if args.format == "json":
        print(_format_report_json(report, args.strict))
    else:
        print(_format_report_text(report, f"Check: {env_path}", colors))

    return 0 if report.is_clean(strict=args.strict) else 1


def _handle_scan(args: argparse.Namespace, colors: Colors) -> int:
    env_path = Path(args.env)
    if not env_path.is_file():
        print(f"Error: env file not found: {env_path}", file=sys.stderr)
        return 2

    env_doc = parse_env_file(env_path)
    report = scan_document(env_doc)

    if args.format == "json":
        print(_format_report_json(report, args.strict))
    else:
        print(_format_report_text(report, f"Scan: {env_path}", colors))

    return 0 if report.is_clean(strict=args.strict) else 1


def _handle_diff(args: argparse.Namespace, colors: Colors) -> int:
    left_path = Path(args.left)
    right_path = Path(args.right)
    for target in (left_path, right_path):
        if not target.is_file():
            print(f"Error: file not found: {target}", file=sys.stderr)
            return 2

    items = diff_documents(
        parse_env_file(left_path),
        parse_env_file(right_path),
        reveal=args.reveal,
        mask_all=args.mask_all,
        include_unchanged=args.show_unchanged,
    )

    if args.format == "json":
        payload = [
            {
                "key": item.key,
                "status": item.status,
                "left": item.left_value,
                "right": item.right_value,
            }
            for item in items
        ]
        print(json.dumps(payload, indent=2))
    else:
        print(_format_diff_text(items, str(left_path), str(right_path), colors))
    return 0


def _handle_example(args: argparse.Namespace, _colors: Colors) -> int:
    env_path = Path(args.env)
    if not env_path.is_file():
        print(f"Error: env file not found: {env_path}", file=sys.stderr)
        return 2

    rendered = generate_example(
        parse_env_file(env_path),
        preserve_non_secrets=args.preserve_non_secrets,
        placeholder=args.placeholder,
    )

    if args.stdout:
        sys.stdout.write(rendered)
        return 0

    out_path = Path(args.output)
    out_path.write_text(rendered, encoding="utf-8")
    print(f"Wrote sanitized template to {out_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Create the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="envguard",
        description="Zero-dependency .env validator, linter, secret-safe differ, and template generator.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    check_p = subparsers.add_parser("check", help="Validate .env against .env.example and/or JSON schema")
    check_p.add_argument("--env", default=".env", help="Path to target .env file (default: .env)")
    check_p.add_argument("--example", default=None, help="Path to .env.example template (default: .env.example when no --schema)")
    check_p.add_argument("--schema", help="Optional path to JSON schema file")
    check_p.add_argument("--allow-extra", action="store_true", help="Do not warn on undocumented variables")
    check_p.add_argument("--no-types", action="store_true", help="Skip @type / schema type validation")
    check_p.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    check_p.add_argument("--format", choices=("text", "json"), default="text")
    check_p.add_argument("--no-color", action="store_true", help="Disable ANSI color output")

    scan_p = subparsers.add_parser("scan", help="Lint a standalone .env file for syntax issues and weak secrets")
    scan_p.add_argument("--env", default=".env", help="Path to target .env file (default: .env)")
    scan_p.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    scan_p.add_argument("--format", choices=("text", "json"), default="text")
    scan_p.add_argument("--no-color", action="store_true", help="Disable ANSI color output")

    diff_p = subparsers.add_parser("diff", help="Diff two .env files with secret masking")
    diff_p.add_argument("left", help="Base .env file")
    diff_p.add_argument("right", help="Target .env file")
    diff_p.add_argument("--reveal", action="store_true", help="Show unmasked secret values")
    diff_p.add_argument("--mask-all", action="store_true", help="Mask all values regardless of key name")
    diff_p.add_argument("--show-unchanged", action="store_true", help="Include unchanged variables")
    diff_p.add_argument("--format", choices=("text", "json"), default="text")
    diff_p.add_argument("--no-color", action="store_true", help="Disable ANSI color output")

    ex_p = subparsers.add_parser("example", help="Generate a sanitized .env.example from .env")
    ex_p.add_argument("--env", default=".env", help="Source .env file (default: .env)")
    ex_p.add_argument("--output", default=".env.example", help="Output path (default: .env.example)")
    ex_p.add_argument("--preserve-non-secrets", action="store_true", help="Keep non-secret values")
    ex_p.add_argument("--placeholder", choices=("empty", "hint"), default="empty")
    ex_p.add_argument("--stdout", action="store_true", help="Print output instead of writing file")
    ex_p.add_argument("--no-color", action="store_true", help="Disable ANSI color output")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for CLI execution."""
    parser = build_parser()
    args = parser.parse_args(argv)
    colors = Colors(_use_color(getattr(args, "no_color", False)))

    handlers = {
        "check": _handle_check,
        "scan": _handle_scan,
        "diff": _handle_diff,
        "example": _handle_example,
    }
    return handlers[args.command](args, colors)
