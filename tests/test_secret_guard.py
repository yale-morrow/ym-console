"""Unit tests for scripts/secret_guard.py."""

from __future__ import annotations

import io
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

from scripts import secret_guard


class TestSecretGuard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel_path: str, content: str | bytes) -> Path:
        target = self.root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        return target

    def test_clean_repo_passes(self) -> None:
        self._write("app.py", "def add(a, b):\n    return a + b\n")
        self._write(".env.example", "HONEYBADGER_CHECKIN_URL=\nAZURE_BACKUP_SAS_URL=\n")
        self._write("docs.md", "Contact support at noreply@example.com for docs.\n")
        self._write("client.py", 'USER_AGENT = "PaperLab/1.0 (noreply@localhost.invalid)"\n')

        findings = secret_guard.scan_directory(self.root)
        self.assertEqual(findings, [])

        out = io.StringIO()
        with redirect_stdout(out):
            rc = secret_guard.main(["--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("OK", out.getvalue())

    def test_forbidden_files_and_whoop_export_dir_flagged(self) -> None:
        self._write(".env", "SECRET=1\n")
        self._write("data/console.sqlite", b"SQLite format 3\x00")
        self._write("data/paper.db", b"SQLite format 3\x00")
        self._write("whoop_export/cycles.csv", "cycle_id,strain\n1,12.4\n")

        findings = secret_guard.scan_directory(self.root)
        rules_by_path = {f.path: f.rule for f in findings}

        self.assertEqual(rules_by_path.get(".env"), "forbidden_file")
        self.assertEqual(rules_by_path.get("data/console.sqlite"), "forbidden_file")
        self.assertEqual(rules_by_path.get("data/paper.db"), "forbidden_file")
        self.assertEqual(rules_by_path.get("whoop_export/"), "forbidden_directory")

    def test_secret_regex_patterns_detected(self) -> None:
        gh_token = "ghp_" + "Ab12Cd34Ef56" * 3
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
        priv_key = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
        bearer = "Bearer " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        generic = 'api_key = "' + "9f8e7d6c5b4a3210fedcba" + '"'
        raw_email = "ops.alert" + "@" + "personal-domain.io"

        self._write(
            "leaks.txt",
            "\n".join(
                [
                    f"token={gh_token}",
                    f"aws={aws_key}",
                    priv_key,
                    f"Authorization: {bearer}",
                    generic,
                    f"owner={raw_email}",
                ]
            )
            + "\n",
        )

        findings = secret_guard.scan_directory(self.root)
        rules = {f.rule for f in findings}

        self.assertIn("github_token", rules)
        self.assertIn("aws_access_key_id", rules)
        self.assertIn("private_key_block", rules)
        self.assertIn("bearer_token", rules)
        self.assertIn("generic_secret_assignment", rules)
        self.assertIn("raw_email", rules)

        err = io.StringIO()
        with redirect_stderr(err):
            rc = secret_guard.main(["--root", str(self.root)])
        self.assertEqual(rc, 1)
        self.assertNotIn(gh_token, err.getvalue())
        self.assertNotIn(aws_key, err.getvalue())

    def test_ignore_pragma_and_binary_file_skipped(self) -> None:
        fake_bearer = "Bearer " + "0123456789abcdef0123456789"
        self._write("fixture.py", f'HEADER = "{fake_bearer}"  # secret-guard: ignore\n')
        self._write("icon.bin", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")

        findings = secret_guard.scan_directory(self.root)
        self.assertEqual(findings, [])

    def test_nonexistent_root_returns_exit_code_2(self) -> None:
        err = io.StringIO()
        with redirect_stderr(err):
            rc = secret_guard.main(["--root", str(self.root / "missing")])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
