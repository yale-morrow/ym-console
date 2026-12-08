#!/usr/bin/env python3
"""Zero-dependency repository secret-leak and forbidden-file guardrail.

Refactored into `SecretGuard` class for clean encapsulation and testability.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path
import re
import sys
from typing import Sequence

IGNORED_DIRS = frozenset({".git", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", ".ruff_cache", "node_modules"})
FORBIDDEN_DIR_NAMES = frozenset({"whoop_export"})
FORBIDDEN_FILE_EXTENSIONS = frozenset({".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm", ".pem", ".key", ".p12", ".pfx"})
ALLOWED_ENV_FILENAMES = frozenset({".env.example", ".env.sample", ".env.template"})
SAFE_EMAIL_DOMAINS = frozenset({
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "localhost.invalid",
    "users.noreply.github.com",
})
IGNORE_PRAGMA = "secret-guard: ignore"
MAX_TEXT_FILE_BYTES = 2 * 1024 * 1024

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,})\b")),
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("provider_api_key", re.compile(r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|(?:sk|rk)_live_[A-Za-z0-9]{16,})\b")),
    ("azure_sas_signature", re.compile(r"[?&]sig=[A-Za-z0-9%+/=]{20,}")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{20,}=*")),
    ("generic_secret_assignment", re.compile(r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\s*[:=]\s*['\"][A-Za-z0-9_\-/.+=]{16,}['\"]")),
)
EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


@dataclass(frozen=True)
class Finding:
    path: str
    line_number: int | None
    rule: str
    message: str

    def format_line(self) -> str:
        loc = f"{self.path}:{self.line_number}" if self.line_number else self.path
        return f"[{self.rule}] {loc} — {self.message}"


class SecretGuard:
    """Scans repository trees for forbidden files/dirs and secret patterns without echoing secret values."""

    def __init__(
        self,
        *,
        ignored_dirs: frozenset[str] = IGNORED_DIRS,
        forbidden_dirs: frozenset[str] = FORBIDDEN_DIR_NAMES,
        forbidden_exts: frozenset[str] = FORBIDDEN_FILE_EXTENSIONS,
        safe_email_domains: frozenset[str] = SAFE_EMAIL_DOMAINS,
    ) -> None:
        self.ignored_dirs = ignored_dirs
        self.forbidden_dirs = forbidden_dirs
        self.forbidden_exts = forbidden_exts
        self.safe_email_domains = safe_email_domains

    def forbidden_filename_reason(self, name: str) -> str | None:
        lower = name.lower()
        if lower == ".env" or (lower.startswith(".env.") and lower not in ALLOWED_ENV_FILENAMES):
            return "Forbidden environment file detected"
        if lower in {"id_rsa", "id_ed25519", "id_ecdsa"}:
            return "Forbidden SSH private key filename detected"
        for ext in self.forbidden_exts:
            if lower.endswith(ext):
                return f"Forbidden file extension ({ext}) detected"
        return None

    def scan_text_file(self, file_path: Path, rel_path: str) -> list[Finding]:
        findings: list[Finding] = []
        try:
            if file_path.stat().st_size > MAX_TEXT_FILE_BYTES:
                return findings
            raw = file_path.read_bytes()
        except OSError:
            return findings
        if b"\x00" in raw[:8192]:
            return findings

        for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
            if IGNORE_PRAGMA in line:
                continue
            for rule_name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(Finding(rel_path, line_no, rule_name, f"Potential secret matched pattern '{rule_name}'"))
            for match in EMAIL_PATTERN.finditer(line):
                if match.group(1).lower() not in self.safe_email_domains:
                    findings.append(Finding(rel_path, line_no, "raw_email", "Raw email address detected (redact or use example.com)"))
                    break
        return findings

    def scan_directory(self, root: Path | str) -> list[Finding]:
        root_path = Path(root).resolve()
        findings: list[Finding] = []
        for dirpath, dirnames, filenames in os.walk(root_path):
            current_dir = Path(dirpath)
            kept_dirs: list[str] = []
            for dname in sorted(dirnames):
                if dname in self.ignored_dirs:
                    continue
                if dname.lower() in self.forbidden_dirs:
                    rel_dir = (current_dir / dname).relative_to(root_path).as_posix()
                    findings.append(Finding(f"{rel_dir}/", None, "forbidden_directory", f"Forbidden directory '{dname}/' must not be committed"))
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs

            for fname in sorted(filenames):
                full_path = current_dir / fname
                if full_path.is_symlink():
                    continue
                rel_path = full_path.relative_to(root_path).as_posix()
                reason = self.forbidden_filename_reason(fname)
                if reason is not None:
                    findings.append(Finding(rel_path, None, "forbidden_file", reason))
                else:
                    findings.extend(self.scan_text_file(full_path, rel_path))
        return findings


def scan_directory(root: Path | str) -> list[Finding]:
    return SecretGuard().scan_directory(root)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan a repository for forbidden files and leaked secrets.")
    parser.add_argument("--root", default=".", help="Repository root directory to scan.")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_dir():
        print(f"secret_guard: error: directory not found: {root}", file=sys.stderr)
        return 2
    findings = SecretGuard().scan_directory(root)
    if findings:
        print(f"secret_guard: FAILED with {len(findings)} finding(s):", file=sys.stderr)
        for item in findings:
            print(f"  - {item.format_line()}", file=sys.stderr)
        return 1
    print(f"secret_guard: OK (0 findings in {root.resolve()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
