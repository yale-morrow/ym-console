"""Unit tests for shared foundation module ym_common.py."""

from __future__ import annotations

from pathlib import Path
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_helpers import ensure_repo_on_path

ensure_repo_on_path()

import ym_common as yc


class TestYmCommon(unittest.TestCase):
    def test_bounded_http_read_rejects_short_content_length(self):
        socket = Mock()
        socket.makefile.return_value = BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n[]")
        response = HTTPResponse(socket)
        response.begin()
        with patch("urllib.request.urlopen", return_value=response):
            result = yc.HttpClient(max_response_bytes=200).get("https://example.test/path")
        self.assertFalse(result.ok)
        self.assertEqual(result.body, b"")
        self.assertEqual(result.error, "Incomplete HTTP response")

    def test_http_client_returns_error_for_incomplete_response(self):
        with patch("urllib.request.urlopen") as open_url:
            response = open_url.return_value.__enter__.return_value
            response.status = 200
            response.read.side_effect = IncompleteRead(b"partial", 99)
            result = yc.HttpClient().get("https://example.test/path")
        self.assertFalse(result.ok)
        self.assertEqual(result.body, b"")
        self.assertEqual(result.status, 200)
        self.assertEqual(result.error, "Incomplete HTTP response")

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
