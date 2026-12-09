"""Unit tests for shared foundation module ym_common.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import ym_common as yc


class TestYmCommon(unittest.TestCase):
    def test_redact_url_query_masks_tokens(self) -> None:
        raw = "https://acct.blob.core.windows.net/backups/console.gz?sv=2024&sig=secretValue1234567890"  # secret-guard: ignore
        redacted = yc.redact_url_query(raw)
        self.assertIn("REDACTED", redacted)
        self.assertNotIn("secretValue", redacted)
        self.assertEqual(yc.redact_url_query("https://example.com/path"), "https://example.com/path")

    def test_json_ttl_cache_roundtrip_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = yc.JsonTtlCache(Path(tmp) / "cache.json", ttl_sec=60)
            self.assertIsNone(cache.read())
            cache.write([{"id": 1, "name": "alpha"}])
            self.assertEqual(cache.read()[0]["name"], "alpha")

            expired = yc.JsonTtlCache(Path(tmp) / "cache.json", ttl_sec=-1)
            self.assertIsNone(expired.read(allow_stale=False))
            self.assertEqual(expired.read(allow_stale=True)[0]["id"], 1)

    def test_json_ttl_cache_rejects_non_object_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = yc.JsonTtlCache(Path(tmp) / "cache.json")
            for payload in ("[]", "null", '"text"', "42"):
                with self.subTest(payload=payload):
                    cache.path.write_text(payload, encoding="utf-8")
                    self.assertIsNone(cache.read())

    def test_utc_now_iso_contains_timezone(self) -> None:
        iso = yc.utc_now_iso()
        self.assertTrue(iso.endswith("+00:00") or iso.endswith("Z"))


if __name__ == "__main__":
    unittest.main()
