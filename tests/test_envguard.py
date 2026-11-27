"""Unit and CLI tests for envguard."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from envguard.cli import main
from envguard.diff import diff_documents, mask_value
from envguard.example import generate_example
from envguard.parser import parse_env_text
from envguard.validator import check_against_example, load_schema, scan_document


class ParserTests(unittest.TestCase):
    def test_parses_quotes_escapes_comments_and_exports(self) -> None:
        raw = """
# App settings
export APP_NAME="My App" # inline comment
SINGLE='literal\\nvalue'
PLAIN=hello_world # trailing note
EMPTY=
"""
        doc = parse_env_text(raw)
        self.assertEqual(doc.issues, [])
        self.assertEqual(
            doc.as_dict,
            {
                "APP_NAME": "My App",
                "SINGLE": "literal\\nvalue",
                "PLAIN": "hello_world",
                "EMPTY": "",
            },
        )
        self.assertTrue(doc.by_key["APP_NAME"].exported)
        self.assertEqual(doc.by_key["APP_NAME"].comment, "inline comment")

    def test_tracks_duplicates_and_syntax_errors(self) -> None:
        raw = """
PORT=3000
BAD_LINE_WITHOUT_EQUALS
123_INVALID=abc
UNTERMINATED="oops
PORT=8080
"""
        doc = parse_env_text(raw)
        self.assertEqual(doc.as_dict["PORT"], "8080")
        self.assertEqual(doc.duplicates, {"PORT": [2, 6]})
        self.assertEqual(len(doc.issues), 3)

    def test_parses_annotations(self) -> None:
        raw = """
# @type port
# @nonempty
PORT=8080

# @optional
# @type enum(dev,staging,prod)
NODE_ENV=prod
"""
        doc = parse_env_text(raw)
        self.assertEqual(doc.by_key["PORT"].annotations.type_hint, "port")
        self.assertTrue(doc.by_key["PORT"].annotations.non_empty)
        self.assertTrue(doc.by_key["NODE_ENV"].annotations.optional)
        self.assertEqual(doc.by_key["NODE_ENV"].annotations.type_hint, "enum(dev,staging,prod)")


class ValidatorTests(unittest.TestCase):
    def test_check_missing_extra_empty_and_types(self) -> None:
        example = parse_env_text(
            """
# @type port
PORT=3000
# @type url
# @nonempty
DATABASE_URL=
# @optional
SENTRY_DSN=
"""
        )
        env = parse_env_text(
            """
PORT=99999
EXTRA_FLAG=1
"""
        )
        report = check_against_example(env, example)
        codes = {f.code for f in report.findings}
        self.assertEqual(codes, {"INVALID_TYPE", "MISSING_KEY", "EXTRA_KEY"})
        self.assertFalse(report.is_clean())

    def test_check_clean_with_allow_extra(self) -> None:
        example = parse_env_text(
            """
# @type port
PORT=3000
# @type bool
DEBUG=false
# @type email
ADMIN_EMAIL=ops@example.com
# @type json
FEATURE_FLAGS={}
"""
        )
        env = parse_env_text(
            """
PORT=8080
DEBUG=true
ADMIN_EMAIL=admin@example.org
FEATURE_FLAGS='{"beta": true}'
LOCAL_ONLY=1
"""
        )
        report = check_against_example(env, example, allow_extra=True)
        self.assertTrue(report.is_clean(strict=True))

    def test_scan_detects_footguns_and_ignores_non_secret_flags(self) -> None:
        env = parse_env_text(
            """
NODE_ENV=production
DEBUG=true
API_KEY=changeme
JWT_SECRET=short
API_KEY_ENABLED=true
APP_TITLE=My Unquoted Title
TRAILING=abc   
"""
        )
        report = scan_document(env)
        by_key = {(f.key, f.code) for f in report.findings}
        self.assertIn(("DEBUG", "DEBUG_IN_PROD"), by_key)
        self.assertIn(("API_KEY", "PLACEHOLDER_VALUE"), by_key)
        self.assertIn(("JWT_SECRET", "WEAK_SECRET"), by_key)
        self.assertIn(("APP_TITLE", "UNQUOTED_SPACES"), by_key)
        self.assertIn(("TRAILING", "TRAILING_WHITESPACE"), by_key)
        self.assertNotIn(("API_KEY_ENABLED", "WEAK_SECRET"), by_key)


class DiffAndExampleTests(unittest.TestCase):
    def test_diff_masks_secrets_and_url_passwords(self) -> None:
        left = parse_env_text(
            "PORT=3000\nAPI_SECRET=supersecretvalue1\nDATABASE_URL=postgres://alice:pw123@db.local:5432/app\n"
        )
        right = parse_env_text(
            "PORT=4000\nAPI_SECRET=supersecretvalue2\nDATABASE_URL=postgres://alice:pw456@db.local:5432/app\nNEW_FLAG=yes\n"
        )
        items = diff_documents(left, right)
        by_key = {item.key: item for item in items}

        self.assertEqual(by_key["PORT"].left_value, "3000")
        self.assertEqual(by_key["PORT"].right_value, "4000")
        self.assertNotIn("supersecretvalue1", by_key["API_SECRET"].left_value or "")
        self.assertIn("****", by_key["API_SECRET"].left_value or "")
        self.assertEqual(by_key["DATABASE_URL"].left_value, "postgres://****:****@db.local:5432/app")
        self.assertEqual(by_key["NEW_FLAG"].status, "added")

        revealed = diff_documents(left, right, reveal=True)
        rev_map = {item.key: item for item in revealed}
        self.assertEqual(rev_map["API_SECRET"].left_value, "supersecretvalue1")

        self.assertEqual(mask_value("ANY_KEY", "", reveal=False), '""')

    def test_generate_example_sanitizes_secrets_and_preserves_comments(self) -> None:
        env = parse_env_text(
            """# Server config
PORT=8080
export API_KEY=sk_live_1234567890
DATABASE_URL=postgres://admin:topsecret@localhost:5432/mydb
"""
        )
        rendered = generate_example(env, preserve_non_secrets=True, placeholder="hint")
        self.assertIn("# Server config", rendered)
        self.assertIn("PORT=8080", rendered)
        self.assertIn("export API_KEY=your_api_key_here", rendered)
        self.assertIn("DATABASE_URL=postgres://user:password@localhost:5432/mydb", rendered)
        self.assertNotIn("sk_live_1234567890", rendered)
        self.assertNotIn("topsecret", rendered)


class CliTests(unittest.TestCase):
    def _run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = main(argv)
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_cli_check_scan_diff_example_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            ex_path = root / ".env.example"
            schema_path = root / ".env.schema.json"
            out_ex_path = root / ".env.generated"

            env_path.write_text("PORT=8080\nSECRET_KEY=very_strong_secret_key_123\n", encoding="utf-8")
            ex_path.write_text("# @type port\nPORT=3000\nSECRET_KEY=\n", encoding="utf-8")
            schema_path.write_text(
                json.dumps({"PORT": {"type": "port"}, "SECRET_KEY": {"non_empty": True}}),
                encoding="utf-8",
            )

            loaded = load_schema(schema_path)
            self.assertIn("PORT", loaded)

            code, out, _ = self._run_cli(
                ["check", "--env", str(env_path), "--example", str(ex_path), "--no-color"]
            )
            self.assertEqual(code, 0)
            self.assertIn("No issues found", out)

            code, _, _ = self._run_cli(
                ["check", "--env", str(env_path), "--schema", str(schema_path), "--no-color"]
            )
            self.assertEqual(code, 0)

            code, out, _ = self._run_cli(
                ["scan", "--env", str(env_path), "--strict", "--format", "json"]
            )
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["ok"])

            code, out, _ = self._run_cli(
                ["diff", str(ex_path), str(env_path), "--format", "json"]
            )
            self.assertEqual(code, 0)
            diff_data = json.loads(out)
            self.assertEqual([item["key"] for item in diff_data], ["PORT", "SECRET_KEY"])

            code, _, _ = self._run_cli(
                ["example", "--env", str(env_path), "--output", str(out_ex_path)]
            )
            self.assertEqual(code, 0)
            generated_text = out_ex_path.read_text(encoding="utf-8")
            self.assertNotIn("very_strong_secret_key_123", generated_text)

    def test_cli_failure_and_strict_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            ex_path = root / ".env.example"

            env_path.write_text("PORT=3000\nAPI_KEY=changeme\n", encoding="utf-8")
            ex_path.write_text("PORT=3000\n", encoding="utf-8")

            # Undocumented key warns: 0 normally, 1 with --strict
            code_normal, _, _ = self._run_cli(
                ["check", "--env", str(env_path), "--example", str(ex_path), "--no-color"]
            )
            code_strict, _, _ = self._run_cli(
                ["check", "--env", str(env_path), "--example", str(ex_path), "--strict", "--no-color"]
            )
            self.assertEqual(code_normal, 0)
            self.assertEqual(code_strict, 1)

            # Missing file returns exit code 2
            code_missing, _, err = self._run_cli(["scan", "--env", str(root / "missing.env")])
            self.assertEqual(code_missing, 2)
            self.assertIn("not found", err)


if __name__ == "__main__":
    unittest.main()
